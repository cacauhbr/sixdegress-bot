"""
Bot SixDegrees para Discord

Instalar:  pip install -U discord.py
Rodar:     DISCORD_TOKEN="seu_token" python bot_sixdegrees.py

Comandos:
  /criar-conta   cria a sua conta (nome/@, localização, cor da barra, bio, foto de perfil)
  /conta         mostra a sua conta (ou a de outra pessoa)
  /editar-conta  muda nome, localização, cor, bio ou foto de perfil
  /post          escreve um post (localização pode ser trocada só naquele post)
  /canal         (admin) define o canal onde os posts são publicados
                 (também cria o webhook do SixDegrees nesse canal)

Foto de perfil:
  - É uma foto só da conta SixDegrees, separada do seu avatar do Discord.
  - Você envia no /criar-conta ou no /editar-conta, no campo "foto".
  - Se não enviar nenhuma, o bot usa seu avatar do Discord.
  - Para voltar a usar o avatar do Discord, use /editar-conta com
    "remover_foto" marcado.

Webhook:
  - Ao definir o canal com /canal, o bot cria um webhook chamado
    "SixDegrees" nesse canal (precisa da permissão Gerenciar Webhooks).
  - Cada post é enviado por esse webhook com:
        nome  = @nome-da-conta
        avatar = foto de perfil da conta (ou avatar do Discord)
    Ou seja, o post aparece como se fosse da sua conta SixDegrees,
    e não como mensagem do bot.
  - Se o bot não conseguir criar/usar o webhook (sem permissão, por
    exemplo), ele volta a enviar o post normalmente pelo bot, com o
    embed de antes — o post não se perde.
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional

import discord
from discord import app_commands

TOKEN = os.getenv("DISCORD_TOKEN")
EMOJI_SIXDEGREES = "<:SixDegrees:1533587221523726486>"
ARQUIVO_DADOS = "dados.json"
COR_PADRAO = 0x2B2D31

# Limite de caracteres por embed (o do Discord é 4096; sobra espaço p/ o cabeçalho)
LIMITE_TEXTO = 3800

MSG_COR_INVALIDA = "Cor inválida. Use o formato hexadecimal, ex.: #1DA1F2"


# ---------- Dados (canais e contas, por servidor) ----------

def carregar() -> dict:
    try:
        with open(ARQUIVO_DADOS, encoding="utf-8") as f:
            dados = json.load(f)
    except FileNotFoundError:
        dados = {}
    dados.setdefault("canais", {})
    dados.setdefault("contas", {})
    return dados


def salvar(dados: dict) -> None:
    with open(ARQUIVO_DADOS, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def pegar_conta(dados: dict, guild_id, user_id) -> Optional[dict]:
    return dados["contas"].get(str(guild_id), {}).get(str(user_id))


def nome_em_uso(dados: dict, guild_id, nome: str, ignorar_user=None) -> bool:
    for uid, conta in dados["contas"].get(str(guild_id), {}).items():
        if uid != str(ignorar_user) and conta["nome"].lower() == nome.lower():
            return True
    return False


def ler_cor(texto: str) -> Optional[int]:
    """Converte '#1DA1F2' (ou '1DA1F2') em inteiro. Retorna None se for inválida."""
    t = texto.strip().lstrip("#")
    if len(t) != 6:
        return None
    try:
        return int(t, 16)
    except ValueError:
        return None


def limpar_nome(nome: str) -> str:
    return nome.strip().lstrip("@").strip()


def foto_da_conta(conta: dict, membro: discord.Member) -> str:
    """Foto de perfil da conta SixDegrees, ou o avatar do Discord se não houver."""
    return conta.get("foto") or membro.display_avatar.url


def foto_eh_imagem(attachment: discord.Attachment) -> bool:
    if attachment.content_type:
        return attachment.content_type.startswith("image/")
    return attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))


# ---------- Webhook ----------

async def pegar_webhook(canal: discord.TextChannel) -> Optional[discord.Webhook]:
    """Busca o webhook 'SixDegrees' do canal ou cria um. None se não der."""
    try:
        for wh in await canal.webhooks():
            if wh.name == "SixDegrees" and wh.user and wh.user.id == canal.guild.me.id:
                return wh
        return await canal.create_webhook(name="SixDegrees")
    except (discord.Forbidden, discord.HTTPException):
        return None


# ---------- Embed da conta ----------

def embed_conta(conta: dict, membro: discord.Member) -> discord.Embed:
    descricao = f"{EMOJI_SIXDEGREES} | **@{conta['nome']}**\n*{conta['localizacao']}*"
    if conta["bio"]:
        descricao += f"\n\n{conta['bio']}"
    embed = discord.Embed(description=descricao, color=conta["cor"])
    embed.set_thumbnail(url=foto_da_conta(conta, membro))
    embed.add_field(name="Posts", value=str(conta["posts"]))
    embed.add_field(name="Conta criada em", value=f"<t:{conta['criada_em']}:D>")
    embed.add_field(name="Cor da barra", value=f"#{conta['cor']:06X}")
    return embed


# ---------- Divisão do texto ----------

def dividir(texto: str, limite: int = LIMITE_TEXTO) -> list[str]:
    """Quebra o texto em blocos, respeitando as linhas sempre que possível."""
    partes, atual = [], ""
    for linha in texto.split("\n"):
        # linha maior que o limite: fatia
        while len(linha) > limite:
            if atual:
                partes.append(atual)
                atual = ""
            partes.append(linha[:limite])
            linha = linha[limite:]
        if atual and len(atual) + len(linha) + 1 > limite:
            partes.append(atual)
            atual = ""
        atual += linha + "\n"
    if atual.strip():
        partes.append(atual)
    return partes


# ---------- Janela para escrever o post ----------

class PostModal(discord.ui.Modal, title="Novo post"):
    texto = discord.ui.TextInput(
        label="Texto do post",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )

    def __init__(self, localizacao: Optional[str], imagem: Optional[discord.Attachment]):
        super().__init__()
        self.localizacao = localizacao
        self.imagem = imagem

    async def on_submit(self, interaction: discord.Interaction):
        dados = carregar()
        gid, uid = interaction.guild_id, interaction.user.id

        conta = pegar_conta(dados, gid, uid)
        if conta is None:
            await interaction.response.send_message(
                "Você precisa criar sua conta primeiro com /criar-conta.", ephemeral=True
            )
            return

        canal_id = dados["canais"].get(str(gid))
        canal = interaction.guild.get_channel(canal_id) if canal_id else None
        if canal is None:
            await interaction.response.send_message(
                "A administração ainda não definiu o canal dos posts.", ephemeral=True
            )
            return

        partes = dividir(self.texto.value)
        if not partes:
            await interaction.response.send_message("O texto está vazio.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        autor = interaction.user  # Member: display_avatar já usa a foto do servidor
        local = self.localizacao or conta["localizacao"]
        foto_url = foto_da_conta(conta, autor)
        # Emoji customizado só aparece na descrição (não no título/autor do embed)
        cabecalho = f"{EMOJI_SIXDEGREES} | **@{conta['nome']}**\n*{local}*\n\n"

        # Webhook: o post sai com o @ e a foto da conta SixDegrees.
        # Se não der para usar o webhook, cai para o envio normal pelo bot.
        webhook = await pegar_webhook(canal)

        try:
            for i, parte in enumerate(partes):
                primeiro = i == 0
                ultimo = i == len(partes) - 1

                embed = discord.Embed(
                    description=(cabecalho if primeiro else "") + parte,
                    color=conta["cor"],
                )
                if primeiro:
                    embed.set_thumbnail(url=foto_url)

                arquivo = None
                if ultimo and self.imagem:
                    arquivo = await self.imagem.to_file()
                    embed.set_image(url=f"attachment://{arquivo.filename}")

                if webhook is not None:
                    await webhook.send(
                        username=f"@{conta['nome']}",
                        avatar_url=foto_url,
                        embed=embed,
                        file=arquivo,
                        wait=True,
                    )
                else:
                    await canal.send(embed=embed, file=arquivo)
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar mensagens nesse canal.", ephemeral=True
            )
            return

        # Soma 1 no contador de posts (recarrega pra não sobrescrever outras mudanças)
        dados = carregar()
        c = pegar_conta(dados, gid, uid)
        if c:
            c["posts"] += 1
            salvar(dados)

        await interaction.followup.send("Post publicado! ✅", ephemeral=True)


# ---------- Bot e comandos ----------

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)


@tree.command(name="canal", description="Define o canal onde os posts serão enviados")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def definir_canal(interaction: discord.Interaction, canal: discord.TextChannel):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Só a administração pode usar.", ephemeral=True)
        return
    dados = carregar()
    dados["canais"][str(interaction.guild_id)] = canal.id
    salvar(dados)

    # Já cria o webhook aqui, pra avisar na hora se faltar permissão.
    webhook = await pegar_webhook(canal)
    extra = (
        " Webhook do SixDegrees criado nesse canal ✅"
        if webhook is not None
        else " ⚠️ Não consegui criar o webhook nesse canal (falta a permissão Gerenciar Webhooks). Os posts ainda vão sair, mas enviados pelo bot."
    )
    await interaction.response.send_message(
        f"Pronto! Os posts agora vão para {canal.mention}.{extra}", ephemeral=True
    )


@tree.command(name="criar-conta", description="Cria sua conta no SixDegrees")
@app_commands.guild_only()
@app_commands.describe(
    nome="Seu @ na rede (2 a 32 caracteres)",
    localizacao="Bandeira + local. Ex.: 🇬🇧 Londres, Inglaterra",
    cor="Cor da barra dos seus posts, em hexadecimal. Ex.: #1DA1F2",
    bio="Uma frase sobre você (opcional)",
    foto="Foto de perfil da sua conta (opcional — senão usa seu avatar do Discord)",
)
async def criar_conta(
    interaction: discord.Interaction,
    nome: app_commands.Range[str, 2, 32],
    localizacao: app_commands.Range[str, 1, 100],
    cor: Optional[str] = None,
    bio: app_commands.Range[str, 1, 200] = None,
    foto: Optional[discord.Attachment] = None,
):
    dados = carregar()
    gid, uid = interaction.guild_id, interaction.user.id

    if pegar_conta(dados, gid, uid):
        await interaction.response.send_message(
            "Você já tem uma conta! Use /editar-conta para mudar alguma coisa.", ephemeral=True
        )
        return

    nome = limpar_nome(nome)
    if len(nome) < 2:
        await interaction.response.send_message(
            "O nome precisa ter pelo menos 2 caracteres.", ephemeral=True
        )
        return
    if nome_em_uso(dados, gid, nome):
        await interaction.response.send_message("Esse @ já está em uso.", ephemeral=True)
        return

    cor_int = COR_PADRAO
    if cor:
        cor_int = ler_cor(cor)
        if cor_int is None:
            await interaction.response.send_message(MSG_COR_INVALIDA, ephemeral=True)
            return

    foto_url = ""
    if foto is not None:
        if not foto_eh_imagem(foto):
            await interaction.response.send_message(
                "A foto precisa ser uma imagem (PNG, JPG, GIF ou WebP).", ephemeral=True
            )
            return
        foto_url = foto.url

    conta_nova = {
        "nome": nome,
        "localizacao": localizacao,
        "cor": cor_int,
        "bio": bio or "",
        "foto": foto_url,
        "posts": 0,
        "criada_em": int(time.time()),
    }
    dados["contas"].setdefault(str(gid), {})[str(uid)] = conta_nova
    salvar(dados)

    await interaction.response.send_message(
        "Conta criada! 🎉", embed=embed_conta(conta_nova, interaction.user), ephemeral=True
    )


@tree.command(name="conta", description="Mostra uma conta do SixDegrees")
@app_commands.guild_only()
@app_commands.describe(usuario="De quem ver a conta (padrão: a sua)")
async def ver_conta(interaction: discord.Interaction, usuario: Optional[discord.Member] = None):
    alvo = usuario or interaction.user
    c = pegar_conta(carregar(), interaction.guild_id, alvo.id)
    if c is None:
        if alvo.id == interaction.user.id:
            msg = "Você ainda não tem conta. Use /criar-conta!"
        else:
            msg = f"{alvo.display_name} ainda não tem conta."
        await interaction.response.send_message(msg, ephemeral=True)
        return
    await interaction.response.send_message(embed=embed_conta(c, alvo), ephemeral=True)


@tree.command(name="editar-conta", description="Edita sua conta do SixDegrees")
@app_commands.guild_only()
@app_commands.describe(
    nome="Novo @",
    localizacao="Nova localização",
    cor="Nova cor da barra, em hexadecimal. Ex.: #1DA1F2",
    bio="Nova bio",
    foto="Nova foto de perfil (substitui a atual)",
    remover_foto="Marca para voltar a usar seu avatar do Discord",
)
async def editar_conta(
    interaction: discord.Interaction,
    nome: app_commands.Range[str, 2, 32] = None,
    localizacao: app_commands.Range[str, 1, 100] = None,
    cor: Optional[str] = None,
    bio: app_commands.Range[str, 1, 200] = None,
    foto: Optional[discord.Attachment] = None,
    remover_foto: bool = False,
):
    dados = carregar()
    gid, uid = interaction.guild_id, interaction.user.id
    c = pegar_conta(dados, gid, uid)
    if c is None:
        await interaction.response.send_message(
            "Você ainda não tem conta. Use /criar-conta!", ephemeral=True
        )
        return

    if not any([nome, localizacao, cor, bio, foto, remover_foto]):
        await interaction.response.send_message(
            "Escolha pelo menos uma coisa para mudar.", ephemeral=True
        )
        return

    if nome:
        nome = limpar_nome(nome)
        if len(nome) < 2:
            await interaction.response.send_message(
                "O nome precisa ter pelo menos 2 caracteres.", ephemeral=True
            )
            return
        if nome_em_uso(dados, gid, nome, ignorar_user=uid):
            await interaction.response.send_message("Esse @ já está em uso.", ephemeral=True)
            return
        c["nome"] = nome
    if localizacao:
        c["localizacao"] = localizacao
    if cor:
        cor_int = ler_cor(cor)
        if cor_int is None:
            await interaction.response.send_message(MSG_COR_INVALIDA, ephemeral=True)
            return
        c["cor"] = cor_int
    if bio:
        c["bio"] = bio
    if foto is not None:
        if not foto_eh_imagem(foto):
            await interaction.response.send_message(
                "A foto precisa ser uma imagem (PNG, JPG, GIF ou WebP).", ephemeral=True
            )
            return
        c["foto"] = foto.url
    elif remover_foto:
        c["foto"] = ""

    salvar(dados)
    await interaction.response.send_message(
        "Conta atualizada! ✅", embed=embed_conta(c, interaction.user), ephemeral=True
    )


@tree.command(name="post", description="Publica um post no SixDegrees")
@app_commands.guild_only()
@app_commands.describe(
    localizacao="Opcional: muda o local só deste post",
    imagem="Imagem opcional (vai no último embed)",
)
async def post(
    interaction: discord.Interaction,
    localizacao: app_commands.Range[str, 1, 100] = None,
    imagem: Optional[discord.Attachment] = None,
):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message(
            "Você precisa criar sua conta primeiro com /criar-conta.", ephemeral=True
        )
        return
    await interaction.response.send_modal(PostModal(localizacao, imagem))


@bot.event
async def on_ready():
    await tree.sync()
    print(f"Bot online como {bot.user}")


def iniciar_keep_alive():
    """Servidorzinho HTTP só pra hospedagem grátis (ex.: Render) não desligar o bot.

    Responde 200 em qualquer rota. Só inicia se a variável PORT existir
    (o Render define ela sozinho). Serve pra um monitor gratuito como o
    UptimeRobot pingar o bot a cada 5 min e manter ele acordado.
    """
    porta = os.getenv("PORT")
    if not porta:
        return

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"SixDegrees online")

        def log_message(self, *args):
            pass

    try:
        servidor = HTTPServer(("0.0.0.0", int(porta)), Handler)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        print(f"Keep-alive na porta {porta}")
    except Exception as e:
        print(f"Keep-alive não iniciou: {e}")


iniciar_keep_alive()
bot.run(TOKEN)
