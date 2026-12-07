"""
Bot SixDegrees para Discord

Instalar:  pip install -U discord.py
Rodar:     DISCORD_TOKEN="seu_token" python bot_sixdegrees.py

Comandos:
  /ajuda         mostra como funciona, como criar a conta e como postar
  /criar-conta   cria a sua conta (Nome da Pessoa, @usuario, cor, bio, foto)
  /conta         mostra a sua conta (ou a de outra pessoa)
  /editar-conta  muda nome, @usuario, cor, bio ou foto
  /excluir-conta apaga a sua conta (com confirmação)
  /post          escreve um post (pode mencionar uma pessoa ou um cargo)
  /canal         (admin) define o canal onde os posts são publicados
                 (também cria o webhook do SixDegrees nesse canal)

Conta:
  - Formato: "Nome da Pessoa — @nomedeusuario"
    Ex.: Carlos Santana — @ocarlosantanaa
  - Não tem mais localização. O campo foi removido.
  - Foto de perfil: é só da conta SixDegrees, separada do avatar do
    Discord. Se não enviar nenhuma, usa o avatar do Discord.

Webhook:
  - Ao definir o canal com /canal, o bot cria um webhook chamado
    "SixDegrees" nesse canal (precisa da permissão Gerenciar Webhooks).
  - Cada post é enviado por esse webhook com nome e foto da conta.
  - Se não der para usar o webhook, ele volta a enviar pelo bot.

Botões em cada post:
  👍 Curtir / 👎 Descurtir — toca de novo para tirar. Um voto por pessoa.
  🔗 Compartilhar — manda o link do post só para você copiar.
  💬 Comentar — abre uma janela para escrever; o comentário vai para
     uma thread "Comentários" daquele post.

Menções no post:
  - Em /post, preencha "mencionar_pessoa" e/ou "mencionar_cargo".
  - O post mostra "Menciona: @fulano" e a pessoa/cargo é marcada de verdade.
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


# ---------- Dados (canais, contas e posts, por servidor) ----------

def carregar() -> dict:
    try:
        with open(ARQUIVO_DADOS, encoding="utf-8") as f:
            dados = json.load(f)
    except FileNotFoundError:
        dados = {}
    dados.setdefault("canais", {})
    dados.setdefault("contas", {})
    dados.setdefault("posts", {})

    # Migração: contas antigas tinham "nome" = @ e "localizacao".
    # Nova conta: "nome" = Nome da Pessoa, "usuario" = @, sem localização.
    for contas_guild in dados["contas"].values():
        for conta in contas_guild.values():
            if "usuario" not in conta:
                conta["usuario"] = conta.get("nome", "")
            conta.pop("localizacao", None)
            conta.setdefault("foto", "")
            conta.setdefault("bio", "")
    return dados


def salvar(dados: dict) -> None:
    with open(ARQUIVO_DADOS, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def pegar_conta(dados: dict, guild_id, user_id) -> Optional[dict]:
    return dados["contas"].get(str(guild_id), {}).get(str(user_id))


def usuario_em_uso(dados: dict, guild_id, usuario: str, ignorar_user=None) -> bool:
    for uid, conta in dados["contas"].get(str(guild_id), {}).items():
        if uid != str(ignorar_user) and conta.get("usuario", "").lower() == usuario.lower():
            return True
    return False


def pegar_post(dados: dict, post_id) -> dict:
    return dados["posts"].setdefault(str(post_id), {
        "curtidas": [],
        "descurtidas": [],
        "comentarios": [],
        "thread_id": None,
    })


def ler_cor(texto: str) -> Optional[int]:
    """Converte '#1DA1F2' (ou '1DA1F2') em inteiro. Retorna None se for inválida."""
    t = texto.strip().lstrip("#")
    if len(t) != 6:
        return None
    try:
        return int(t, 16)
    except ValueError:
        return None


def limpar_usuario(usuario: str) -> str:
    return usuario.strip().lstrip("@").strip()


def usuario_valido(usuario: str) -> bool:
    return bool(usuario) and all(c.isalnum() or c in "._" for c in usuario)


def foto_da_conta(conta: dict, membro: discord.Member) -> str:
    """Foto de perfil da conta SixDegrees, ou o avatar do Discord se não houver."""
    return conta.get("foto") or membro.display_avatar.url


def foto_eh_imagem(attachment: discord.Attachment) -> bool:
    if attachment.content_type:
        return attachment.content_type.startswith("image/")
    return attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))


def titulo_conta(conta: dict) -> str:
    """'Nome da Pessoa — @usuario'."""
    usuario = conta.get("usuario") or conta.get("nome", "")
    return f"{conta['nome']} — @{usuario}"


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


# ---------- Embed da conta e de ajuda ----------

def embed_conta(conta: dict, membro: discord.Member) -> discord.Embed:
    descricao = f"{EMOJI_SIXDEGREES} | **{titulo_conta(conta)}**"
    if conta["bio"]:
        descricao += f"\n\n{conta['bio']}"
    embed = discord.Embed(description=descricao, color=conta["cor"])
    embed.set_thumbnail(url=foto_da_conta(conta, membro))
    embed.add_field(name="Posts", value=str(conta["posts"]))
    embed.add_field(name="Conta criada em", value=f"<t:{conta['criada_em']}:D>")
    embed.add_field(name="Cor da barra", value=f"#{conta['cor']:06X}")
    return embed


def embed_ajuda() -> discord.Embed:
    embed = discord.Embed(
        title=f"{EMOJI_SIXDEGREES} SixDegrees — Como funciona",
        description="Uma rede dentro do Discord. Você cria uma conta com seu nome e @, e posta no canal definido pela administração. Cada post sai com seu nome e sua foto.",
        color=COR_PADRAO,
    )
    embed.add_field(
        name="1️⃣ Criar sua conta",
        value="Use **/criar-conta** e preencha:\n• **nome:** seu nome, ex.: Carlos Santana\n• **usuario:** seu @, ex.: ocarlosantanaa\n• **cor, bio e foto:** opcionais",
        inline=False,
    )
    embed.add_field(
        name="2️⃣ Criar um post",
        value="Use **/post**, escreva o texto na janela que abrir.\nPara marcar alguém, preencha **mencionar_pessoa** ou **mencionar_cargo** — o post mostra “Menciona: @fulano” e a pessoa é marcada.",
        inline=False,
    )
    embed.add_field(
        name="3️⃣ Botões do post",
        value="👍 **Curtir** e 👎 **Descurtir** — toque de novo para tirar o voto.\n🔗 **Compartilhar** — recebe o link do post.\n💬 **Comentar** — escreve um comentário, que vai para a thread do post.",
        inline=False,
    )
    embed.add_field(
        name="4️⃣ Ver e gerenciar sua conta",
        value="**/conta** — vê a sua conta ou a de outra pessoa.\n**/editar-conta** — muda nome, @, cor, bio ou foto.\n**/excluir-conta** — apaga sua conta (pede confirmação).",
        inline=False,
    )
    embed.add_field(
        name="Para a administração",
        value="**/canal** — define o canal onde os posts são publicados e cria o webhook do SixDegrees.",
        inline=False,
    )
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


# ---------- Botões do post (curtir / descurtir / compartilhar / comentar) ----------

class PostView(discord.ui.View):
    def __init__(self, post_id):
        super().__init__(timeout=None)
        self.post_id = str(post_id)
        self.atualizar_rotulos()

        self.btn_curtir = discord.ui.Button(
            label=self.rotulo_curtir, style=discord.ButtonStyle.secondary,
            custom_id=f"like:{self.post_id}",
        )
        self.btn_curtir.callback = self.curtir
        self.add_item(self.btn_curtir)

        self.btn_descurtir = discord.ui.Button(
            label=self.rotulo_descurtir, style=discord.ButtonStyle.secondary,
            custom_id=f"dislike:{self.post_id}",
        )
        self.btn_descurtir.callback = self.descurtir
        self.add_item(self.btn_descurtir)

        self.btn_compartilhar = discord.ui.Button(
            label="🔗 Compartilhar", style=discord.ButtonStyle.secondary,
            custom_id=f"share:{self.post_id}",
        )
        self.btn_compartilhar.callback = self.compartilhar
        self.add_item(self.btn_compartilhar)

        self.btn_comentar = discord.ui.Button(
            label=self.rotulo_comentar, style=discord.ButtonStyle.secondary,
            custom_id=f"comment:{self.post_id}",
        )
        self.btn_comentar.callback = self.comentar
        self.add_item(self.btn_comentar)

    def atualizar_rotulos(self):
        post = pegar_post(carregar(), self.post_id)
        self.rotulo_curtir = f"👍 {len(post.get('curtidas', []))}"
        self.rotulo_descurtir = f"👎 {len(post.get('descurtidas', []))}"
        self.rotulo_comentar = f"💬 {len(post.get('comentarios', []))}"
        if hasattr(self, "btn_curtir"):
            self.btn_curtir.label = self.rotulo_curtir
            self.btn_descurtir.label = self.rotulo_descurtir
            self.btn_comentar.label = self.rotulo_comentar

    async def _alternar_voto(self, interaction: discord.Interaction, campo: str, outro: str):
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        uid = str(interaction.user.id)
        lista = post.setdefault(campo, [])
        outra = post.setdefault(outro, [])
        if uid in lista:
            lista.remove(uid)  # tocou de novo: tira o voto
        else:
            lista.append(uid)
            if uid in outra:
                outra.remove(uid)  # não dá para curtir e descurtir ao mesmo tempo
        salvar(dados)
        self.atualizar_rotulos()
        await interaction.response.edit_message(view=self)

    async def curtir(self, interaction: discord.Interaction):
        await self._alternar_voto(interaction, "curtidas", "descurtidas")

    async def descurtir(self, interaction: discord.Interaction):
        await self._alternar_voto(interaction, "descurtidas", "curtidas")

    async def compartilhar(self, interaction: discord.Interaction):
        link = interaction.message.jump_url if interaction.message else "Link indisponível."
        await interaction.response.send_message(
            f"Link do post para compartilhar:\n{link}", ephemeral=True
        )

    async def comentar(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CommentModal(self.post_id))


class CommentModal(discord.ui.Modal, title="Comentar"):
    texto = discord.ui.TextInput(
        label="Seu comentário",
        style=discord.TextStyle.paragraph,
        max_length=1000,
    )

    def __init__(self, post_id):
        super().__init__()
        self.post_id = str(post_id)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)

        dados = carregar()
        conta = pegar_conta(dados, interaction.guild_id, interaction.user.id)
        autor = titulo_conta(conta) if conta else interaction.user.display_name
        cor = conta["cor"] if conta else COR_PADRAO
        foto = foto_da_conta(conta, interaction.user) if conta else interaction.user.display_avatar.url

        post = pegar_post(dados, self.post_id)
        post.setdefault("comentarios", []).append({
            "autor": autor,
            "texto": self.texto.value,
            "em": int(time.time()),
        })
        salvar(dados)

        embed = discord.Embed(description=self.texto.value, color=cor)
        embed.set_author(name=autor, icon_url=foto)

        # Comentário vai para a thread do post (cria na primeira vez).
        enviado = False
        try:
            canal = interaction.channel
            msg_original = await canal.fetch_message(int(self.post_id))
            thread = None
            if post.get("thread_id"):
                thread = interaction.guild.get_thread(post["thread_id"])
            if thread is None:
                thread = await msg_original.create_thread(
                    name="💬 Comentários", auto_archive_duration=1440
                )
                dados = carregar()
                pegar_post(dados, self.post_id)["thread_id"] = thread.id
                salvar(dados)
            await thread.send(embed=embed)
            enviado = True
        except Exception:
            enviado = False

        if not enviado:
            try:
                msg_original = await interaction.channel.fetch_message(int(self.post_id))
                await msg_original.reply(embed=embed)
            except Exception:
                await interaction.channel.send(embed=embed)

        # Atualiza o contador de comentários no botão do post original.
        try:
            msg_original = await interaction.channel.fetch_message(int(self.post_id))
            await msg_original.edit(view=PostView(self.post_id))
        except Exception:
            pass

        await interaction.followup.send("Comentário publicado! ✅", ephemeral=True)


# ---------- Janela para escrever o post ----------

class PostModal(discord.ui.Modal, title="Novo post"):
    texto = discord.ui.TextInput(
        label="Texto do post",
        style=discord.TextStyle.paragraph,
        max_length=4000,
    )

    def __init__(self, imagem=None, mencionar_pessoa=None, mencionar_cargo=None):
        super().__init__()
        self.imagem = imagem
        self.mencionar_pessoa = mencionar_pessoa
        self.mencionar_cargo = mencionar_cargo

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

        autor = interaction.user
        foto_url = foto_da_conta(conta, autor)

        mencoes = []
        if self.mencionar_pessoa is not None:
            mencoes.append(self.mencionar_pessoa.mention)
        if self.mencionar_cargo is not None:
            mencoes.append(self.mencionar_cargo.mention)
        cabecalho = f"{EMOJI_SIXDEGREES} | **{titulo_conta(conta)}**\n"
        if mencoes:
            cabecalho += f"Menciona: {' '.join(mencoes)}\n"
        cabecalho += "\n"

        webhook = await pegar_webhook(canal)
        ultima_msg = None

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

                # A menção vai no conteúdo (só no primeiro bloco) para
                # a pessoa/cargo receber a notificação de verdade.
                conteudo = " ".join(mencoes) if (primeiro and mencoes) else None

                if webhook is not None:
                    ultima_msg = await webhook.send(
                        username=titulo_conta(conta),
                        avatar_url=foto_url,
                        content=conteudo,
                        embed=embed,
                        file=arquivo,
                        wait=True,
                    )
                else:
                    ultima_msg = await canal.send(content=conteudo, embed=embed, file=arquivo)
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar mensagens nesse canal.", ephemeral=True
            )
            return

        # Botões só na última mensagem do post (para não duplicar).
        if ultima_msg is not None:
            dados = carregar()
            pegar_post(dados, ultima_msg.id)
            salvar(dados)
            try:
                await ultima_msg.edit(view=PostView(ultima_msg.id))
            except Exception:
                pass

        # Soma 1 no contador de posts (recarrega pra não sobrescrever outras mudanças)
        dados = carregar()
        c = pegar_conta(dados, gid, uid)
        if c:
            c["posts"] += 1
            salvar(dados)

        await interaction.followup.send("Post publicado! ✅", ephemeral=True)


# ---------- Confirmação de exclusão da conta ----------

class ConfirmExcluirView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="Sim, excluir minha conta", style=discord.ButtonStyle.danger)
    async def confirmar(self, interaction: discord.Interaction, button: discord.ui.Button):
        dados = carregar()
        contas = dados["contas"].get(str(interaction.guild_id), {})
        if str(interaction.user.id) in contas:
            del contas[str(interaction.user.id)]
            salvar(dados)
            await interaction.response.edit_message(
                content="Sua conta foi excluída. Seus posts antigos continuam no canal.",
                view=None,
            )
        else:
            await interaction.response.edit_message(
                content="Você já não tem conta.", view=None
            )

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Exclusão cancelada. Sua conta continua normal.", view=None
        )


# ---------- Bot e comandos ----------

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)


@tree.command(name="ajuda", description="Mostra como funciona o SixDegrees")
@app_commands.guild_only()
async def ajuda(interaction: discord.Interaction):
    await interaction.response.send_message(embed=embed_ajuda(), ephemeral=True)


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
    nome="Seu nome, ex.: Carlos Santana",
    usuario="Seu @, sem o @, ex.: ocarlosantanaa",
    cor="Cor da barra dos seus posts, em hexadecimal. Ex.: #1DA1F2",
    bio="Uma frase sobre você (opcional)",
    foto="Foto de perfil da sua conta (opcional — senão usa seu avatar do Discord)",
)
async def criar_conta(
    interaction: discord.Interaction,
    nome: app_commands.Range[str, 2, 50],
    usuario: app_commands.Range[str, 2, 32],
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

    nome = nome.strip()
    usuario = limpar_usuario(usuario)
    if not usuario_valido(usuario):
        await interaction.response.send_message(
            "O @ só pode ter letras, números, ponto e underline, sem espaços.", ephemeral=True
        )
        return
    if usuario_em_uso(dados, gid, usuario):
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
        "usuario": usuario,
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
    nome="Novo nome",
    usuario="Novo @, sem o @",
    cor="Nova cor da barra, em hexadecimal. Ex.: #1DA1F2",
    bio="Nova bio",
    foto="Nova foto de perfil (substitui a atual)",
    remover_foto="Marca para voltar a usar seu avatar do Discord",
)
async def editar_conta(
    interaction: discord.Interaction,
    nome: app_commands.Range[str, 2, 50] = None,
    usuario: app_commands.Range[str, 2, 32] = None,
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

    if not any([nome, usuario, cor, bio, foto, remover_foto]):
        await interaction.response.send_message(
            "Escolha pelo menos uma coisa para mudar.", ephemeral=True
        )
        return

    if nome:
        c["nome"] = nome.strip()
    if usuario:
        usuario = limpar_usuario(usuario)
        if not usuario_valido(usuario):
            await interaction.response.send_message(
                "O @ só pode ter letras, números, ponto e underline, sem espaços.", ephemeral=True
            )
            return
        if usuario_em_uso(dados, gid, usuario, ignorar_user=uid):
            await interaction.response.send_message("Esse @ já está em uso.", ephemeral=True)
            return
        c["usuario"] = usuario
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


@tree.command(name="excluir-conta", description="Apaga a sua conta do SixDegrees")
@app_commands.guild_only()
async def excluir_conta(interaction: discord.Interaction):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message(
            "Você ainda não tem conta.", ephemeral=True
        )
        return
    await interaction.response.send_message(
        "Tem certeza? Isso apaga sua conta do SixDegrees. Seus posts antigos continuam no canal.",
        view=ConfirmExcluirView(),
        ephemeral=True,
    )


@tree.command(name="post", description="Publica um post no SixDegrees")
@app_commands.guild_only()
@app_commands.describe(
    imagem="Imagem opcional (vai no último embed)",
    mencionar_pessoa="Opcional: marca uma pessoa no post (Menciona: @)",
    mencionar_cargo="Opcional: marca um cargo/partido no post (Menciona: @)",
)
async def post(
    interaction: discord.Interaction,
    imagem: Optional[discord.Attachment] = None,
    mencionar_pessoa: Optional[discord.Member] = None,
    mencionar_cargo: Optional[discord.Role] = None,
):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message(
            "Você precisa criar sua conta primeiro com /criar-conta.", ephemeral=True
        )
        return
    await interaction.response.send_modal(PostModal(imagem, mencionar_pessoa, mencionar_cargo))


@bot.event
async def on_ready():
    # Re-registra os botões dos posts antigos para continuarem funcionando
    # depois que o bot reinicia (views persistentes).
    for post_id in list(carregar().get("posts", {}).keys()):
        try:
            bot.add_view(PostView(post_id))
        except Exception:
            pass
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
