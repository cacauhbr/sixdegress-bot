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
  /configurar-emojis (admin) troca os emojis dos botões pelos do servidor

Conta:
  - Formato: "Nome da Pessoa — @nomedeusuario"
    Ex.: Carlos Santana — @ocarlosantanaa
  - Foto de perfil: é só da conta SixDegrees, separada do avatar do
    Discord. Se não enviar nenhuma, usa o avatar do Discord.

Webhook:
  - Ao definir o canal com /canal, o bot cria um webhook chamado
    "SixDegrees" nesse canal (precisa da permissão Gerenciar Webhooks).
  - Cada post é enviado por esse webhook com nome e foto da conta.

Botões em cada post (5, numa linha só):
  Curtir / Não gostei — toca de novo para tirar. Um voto por pessoa.
  Compartilhar — SÓ conta o clique. Não abre nada nem manda para ninguém.
    Toca uma vez para registrar, toca de novo para tirar.
  Comentar — abre uma janela; o comentário sai como resposta ANEXADA
    ao post (um embed grudado nele, visível no canal). Cada comentário
    tem um botão Responder, para comentar o comentário de outra pessoa.
  Ver interações — só o autor do post e a administração veem quem
    curtiu, quem não gostou, quem compartilhou e quem comentou.

Emojis do servidor (admin):
  /configurar-emojis curtir:<:nome:id> ... — cola o emoji do servidor.
  Para copiar um emoji customizado, digite \\:nome: no Discord.
  Sem configurar, o bot usa os emojis normais.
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
LIMITE_TEXTO = 3800
MSG_COR_INVALIDA = "Cor inválida. Use o formato hexadecimal, ex.: #1DA1F2"


# ---------- Dados ----------

def carregar() -> dict:
    try:
        with open(ARQUIVO_DADOS, encoding="utf-8") as f:
            dados = json.load(f)
    except FileNotFoundError:
        dados = {}
    dados.setdefault("canais", {})
    dados.setdefault("contas", {})
    dados.setdefault("posts", {})
    dados.setdefault("configs", {})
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
        "curtidas": [], "descurtidas": [], "compartilhamentos": [],
        "comentarios": [], "nomes": {}, "autor_id": None,
        "guild_id": None, "canal_id": None, "thread_id": None,
    })


def pegar_config(dados: dict, guild_id) -> dict:
    return dados["configs"].setdefault(str(guild_id), {})


def registrar_nome(post: dict, user, conta):
    nome = titulo_conta(conta) if conta else user.display_name
    post.setdefault("nomes", {})[str(user.id)] = nome


def ler_cor(texto: str) -> Optional[int]:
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
    return conta.get("foto") or membro.display_avatar.url


def foto_eh_imagem(attachment: discord.Attachment) -> bool:
    if attachment.content_type:
        return attachment.content_type.startswith("image/")
    return attachment.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))


def titulo_conta(conta: dict) -> str:
    usuario = conta.get("usuario") or conta.get("nome", "")
    return f"{conta['nome']} — @{usuario}"


def parse_emoji(valor, fallback):
    """Aceita emoji normal ('👍') ou customizado ('<:nome:123>')."""
    if not valor:
        return fallback
    valor = str(valor).strip()
    if valor.startswith("<"):
        try:
            return discord.PartialEmoji.from_str(valor)
        except Exception:
            return fallback
    return valor


def nome_de_lista(post: dict, campo: str) -> str:
    ids = post.get(campo, []) or []
    if not ids:
        return "Ninguém ainda."
    nomes = post.get("nomes", {}) or {}
    return "\n".join(f"• {nomes.get(str(i), f'<@{i}>')}" for i in ids)


# ---------- Webhook ----------

async def pegar_webhook(canal: discord.TextChannel) -> Optional[discord.Webhook]:
    try:
        for wh in await canal.webhooks():
            if wh.name == "SixDegrees" and wh.user and wh.user.id == canal.guild.me.id:
                return wh
        return await canal.create_webhook(name="SixDegrees")
    except (discord.Forbidden, discord.HTTPException):
        return None


# ---------- Embeds ----------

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
        value="Use **/criar-conta**:\n• **nome:** seu nome, ex.: Carlos Santana\n• **usuario:** seu @, ex.: ocarlosantanaa\n• **cor, bio e foto:** opcionais",
        inline=False,
    )
    embed.add_field(
        name="2️⃣ Criar um post",
        value="Use **/post** e escreva o texto na janela que abrir.\nPara marcar alguém, preencha **mencionar_pessoa** ou **mencionar_cargo** — o post mostra “Menciona: @fulano” e a pessoa é marcada.",
        inline=False,
    )
    embed.add_field(
        name="3️⃣ Botões do post",
        value="**Curtir** e **Não gostei** — toque de novo para tirar o voto.\n**Compartilhar** — só conta o clique, não manda para ninguém.\n**Comentar** — o comentário sai grudado no post, como resposta. Cada comentário tem **Responder** para comentar o comentário.\n**Ver interações** — só o autor e a administração veem quem curtiu, não gostou, compartilhou e comentou.",
        inline=False,
    )
    embed.add_field(
        name="4️⃣ Ver e gerenciar sua conta",
        value="**/conta** — vê a sua conta ou a de outra pessoa.\n**/editar-conta** — muda nome, @, cor, bio ou foto.\n**/excluir-conta** — apaga sua conta (pede confirmação).",
        inline=False,
    )
    embed.add_field(
        name="Para a administração",
        value="**/canal** — define o canal dos posts e cria o webhook.\n**/configurar-emojis** — troca os emojis dos botões pelos emojis do servidor.",
        inline=False,
    )
    return embed


def embed_interacoes(post: dict) -> discord.Embed:
    comentarios = post.get("comentarios", []) or []
    texto_comentarios = "Ninguém ainda."
    if comentarios:
        linhas = []
        for c in comentarios:
            linhas.append(f"• {c.get('autor', '?')}: {str(c.get('texto', ''))[:100]}")
        texto_comentarios = "\n".join(linhas)
    embed = discord.Embed(title="👀 Quem interagiu com este post", color=COR_PADRAO)
    embed.add_field(name=f"👍 Curtiram ({len(post.get('curtidas', []))})",
                    value=nome_de_lista(post, "curtidas"), inline=False)
    embed.add_field(name=f"👎 Não gostaram ({len(post.get('descurtidas', []))})",
                    value=nome_de_lista(post, "descurtidas"), inline=False)
    embed.add_field(name=f"🔗 Compartilharam ({len(post.get('compartilhamentos', []))})",
                    value=nome_de_lista(post, "compartilhamentos"), inline=False)
    embed.add_field(name=f"💬 Comentaram ({len(comentarios)})",
                    value=texto_comentarios, inline=False)
    return embed


def dividir(texto: str, limite: int = LIMITE_TEXTO) -> list[str]:
    partes, atual = [], ""
    for linha in texto.split("\n"):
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


# ---------- Botões do post ----------

class PostView(discord.ui.View):
    def __init__(self, post_id, guild_id=None):
        super().__init__(timeout=None)
        self.post_id = str(post_id)
        self.guild_id = guild_id
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        if guild_id is None:
            guild_id = post.get("guild_id")
        self.guild_id = guild_id
        config = dados.get("configs", {}).get(str(guild_id), {}) if guild_id else {}

        self.atualizar_rotulos()

        # custom_id FIXO (sem o id do post): assim um único view genérico,
        # registrado no on_ready, consegue atender QUALQUER post, mesmo
        # depois que o bot reinicia e o dados.json some no Render grátis.
        # O id do post é descoberto na hora pelo interaction.message.id.
        self.btn_curtir = discord.ui.Button(
            emoji=parse_emoji(config.get("emoji_curtir"), "👍"),
            label=self.rotulo_curtir, style=discord.ButtonStyle.secondary,
            custom_id="like",
        )
        self.btn_curtir.callback = self.curtir
        self.add_item(self.btn_curtir)

        self.btn_descurtir = discord.ui.Button(
            emoji=parse_emoji(config.get("emoji_descurtir"), "👎"),
            label=self.rotulo_descurtir, style=discord.ButtonStyle.secondary,
            custom_id="dislike",
        )
        self.btn_descurtir.callback = self.descurtir
        self.add_item(self.btn_descurtir)

        self.btn_compartilhar = discord.ui.Button(
            emoji=parse_emoji(config.get("emoji_compartilhar"), "🔗"),
            label=self.rotulo_compartilhar, style=discord.ButtonStyle.secondary,
            custom_id="share",
        )
        self.btn_compartilhar.callback = self.compartilhar
        self.add_item(self.btn_compartilhar)

        self.btn_comentar = discord.ui.Button(
            emoji=parse_emoji(config.get("emoji_comentar"), "💬"),
            label=self.rotulo_comentar, style=discord.ButtonStyle.secondary,
            custom_id="comment",
        )
        self.btn_comentar.callback = self.comentar
        self.add_item(self.btn_comentar)

        self.btn_ver = discord.ui.Button(
            emoji="👀", label="Ver", style=discord.ButtonStyle.secondary,
            custom_id="view",
        )
        self.btn_ver.callback = self.ver_interacoes
        self.add_item(self.btn_ver)

    def atualizar_rotulos(self):
        post = pegar_post(carregar(), self.post_id)
        self.rotulo_curtir = str(len(post.get("curtidas", [])))
        self.rotulo_descurtir = str(len(post.get("descurtidas", [])))
        # Compartilhar: só o emoji + o número, sem a palavra "Compartilhar".
        self.rotulo_compartilhar = str(len(post.get("compartilhamentos", [])))
        self.rotulo_comentar = str(len(post.get("comentarios", [])))
        if hasattr(self, "btn_curtir"):
            self.btn_curtir.label = self.rotulo_curtir
            self.btn_descurtir.label = self.rotulo_descurtir
            self.btn_compartilhar.label = self.rotulo_compartilhar
            self.btn_comentar.label = self.rotulo_comentar

    async def _alternar_voto(self, interaction: discord.Interaction, campo: str, outro: str):
        if interaction.message is not None:
            self.post_id = str(interaction.message.id)
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        registrar_nome(post, interaction.user,
                       pegar_conta(dados, interaction.guild_id, interaction.user.id))
        uid = str(interaction.user.id)
        lista = post.setdefault(campo, [])
        outra = post.setdefault(outro, [])
        if uid in lista:
            lista.remove(uid)
        else:
            lista.append(uid)
            if uid in outra:
                outra.remove(uid)
        salvar(dados)
        self.atualizar_rotulos()
        await interaction.response.edit_message(view=self)

    async def curtir(self, interaction: discord.Interaction):
        await self._alternar_voto(interaction, "curtidas", "descurtidas")

    async def descurtir(self, interaction: discord.Interaction):
        await self._alternar_voto(interaction, "descurtidas", "curtidas")

    async def compartilhar(self, interaction: discord.Interaction):
        # Compartilhar SÓ conta o clique. Não abre DM, não manda link.
        if interaction.message is not None:
            self.post_id = str(interaction.message.id)
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        registrar_nome(post, interaction.user,
                       pegar_conta(dados, interaction.guild_id, interaction.user.id))
        uid = str(interaction.user.id)
        lista = post.setdefault("compartilhamentos", [])
        if uid in lista:
            lista.remove(uid)
            msg = "Compartilhamento removido."
        else:
            lista.append(uid)
            msg = "Compartilhamento registrado ✅"
        salvar(dados)
        self.atualizar_rotulos()
        await interaction.response.send_message(msg, ephemeral=True)
        try:
            await interaction.message.edit(view=self)
        except Exception:
            pass

    async def comentar(self, interaction: discord.Interaction):
        post_id = str(interaction.message.id) if interaction.message is not None else self.post_id
        await interaction.response.send_modal(CommentModal(post_id))

    async def ver_interacoes(self, interaction: discord.Interaction):
        if interaction.message is not None:
            self.post_id = str(interaction.message.id)
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        autor_id = post.get("autor_id")
        eh_admin = interaction.user.guild_permissions.administrator
        if autor_id is not None and str(interaction.user.id) != str(autor_id) and not eh_admin:
            await interaction.response.send_message(
                "Só o autor do post e a administração podem ver quem interagiu.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(embed=embed_interacoes(post), ephemeral=True)


# ---------- Views genéricas (sobrevivem a reinício) ----------
# Um único view com custom_id fixo, registrado no on_ready, atende todos
# os posts. Sem isso, depois de um restart no Render o dados.json some
# e o bot não sabe mais quais posts existem — os botões morrem.

class GenericPostView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for emoji, label, cid, cb in [
            ("👍", "0", "like", self.curtir),
            ("👎", "0", "dislike", self.descurtir),
            ("🔗", "0", "share", self.compartilhar),
            ("💬", "0", "comment", self.comentar),
            ("👀", "Ver", "view", self.ver),
        ]:
            btn = discord.ui.Button(emoji=emoji, label=label, style=discord.ButtonStyle.secondary, custom_id=cid)
            btn.callback = cb
            self.add_item(btn)

    def _view_do_post(self, interaction):
        post_id = str(interaction.message.id) if interaction.message else "0"
        return PostView(post_id, interaction.guild_id)

    async def curtir(self, interaction: discord.Interaction):
        await self._view_do_post(interaction)._alternar_voto(interaction, "curtidas", "descurtidas")

    async def descurtir(self, interaction: discord.Interaction):
        await self._view_do_post(interaction)._alternar_voto(interaction, "descurtidas", "curtidas")

    async def compartilhar(self, interaction: discord.Interaction):
        await self._view_do_post(interaction).compartilhar(interaction)

    async def comentar(self, interaction: discord.Interaction):
        await self._view_do_post(interaction).comentar(interaction)

    async def ver(self, interaction: discord.Interaction):
        await self._view_do_post(interaction).ver_interacoes(interaction)


class GenericResponderView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        btn = discord.ui.Button(emoji="💬", label="Responder",
                                style=discord.ButtonStyle.secondary, custom_id="reply")
        btn.callback = self.responder
        self.add_item(btn)

    async def responder(self, interaction: discord.Interaction):
        # O id do post vai no rodapé do embed do comentário, para
        # sobreviver a reinício mesmo sem o dados.json.
        post_id = None
        try:
            footer = interaction.message.embeds[0].footer.text or ""
            if footer.startswith("post:"):
                post_id = footer.split(":", 1)[1].strip()
        except Exception:
            post_id = None
        if not post_id and interaction.message.reference is not None:
            post_id = str(interaction.message.reference.message_id)
        reply_to = str(interaction.message.id) if interaction.message else None
        await interaction.response.send_modal(CommentModal(post_id or "0", reply_to_id=reply_to))


class ResponderView(discord.ui.View):
    """Botão Responder em cada comentário, para comentar o comentário."""
    def __init__(self, post_id, comment_msg_id):
        super().__init__(timeout=None)
        self.post_id = str(post_id)
        self.comment_msg_id = str(comment_msg_id)
        btn = discord.ui.Button(
            emoji="💬", label="Responder", style=discord.ButtonStyle.secondary,
            custom_id="reply",
        )
        btn.callback = self.responder
        self.add_item(btn)

    async def responder(self, interaction: discord.Interaction):
        await interaction.response.send_modal(
            CommentModal(self.post_id, reply_to_id=self.comment_msg_id)
        )


class CommentModal(discord.ui.Modal, title="Comentar"):
    texto = discord.ui.TextInput(
        label="Seu comentário", style=discord.TextStyle.paragraph, max_length=1000,
    )

    def __init__(self, post_id, reply_to_id=None):
        super().__init__()
        self.post_id = str(post_id)
        self.reply_to_id = str(reply_to_id) if reply_to_id else None

    async def on_submit(self, interaction: discord.Interaction):
        # Tudo dentro de try/except: antes, qualquer erro aqui fazia o
        # modal sumir sem deixar nada — nem o comentário, nem um aviso.
        # Agora o erro aparece nos Logs do Render E para você.
        await interaction.response.defer(ephemeral=True)
        try:
            dados = carregar()
            conta = pegar_conta(dados, interaction.guild_id, interaction.user.id)
            autor = titulo_conta(conta) if conta else interaction.user.display_name
            cor = conta["cor"] if conta else COR_PADRAO
            foto = foto_da_conta(conta, interaction.user) if conta else interaction.user.display_avatar.url

            # Canal de forma robusta: interaction.channel pode vir vazio
            # no envio de um modal. Usa o canal salvo no post como plano B.
            post_dados = pegar_post(dados, self.post_id)
            canal = interaction.channel
            if canal is None and post_dados.get("canal_id") and interaction.guild:
                canal = interaction.guild.get_channel(int(post_dados["canal_id"]))
            if canal is None and post_dados.get("canal_id"):
                try:
                    canal = await bot.fetch_channel(int(post_dados["canal_id"]))
                except Exception:
                    canal = None
            if canal is None:
                raise RuntimeError("Não consegui achar o canal do post.")

            alvo_id = self.reply_to_id or self.post_id
            msg_alvo = None
            try:
                msg_alvo = await canal.fetch_message(int(alvo_id))
            except Exception as e:
                print(f"[comentario] não achei a mensagem alvo {alvo_id}: {e}")
                msg_alvo = None

            embed = discord.Embed(description=self.texto.value, color=cor)
            embed.set_author(name=autor, icon_url=foto)
            embed.set_footer(text=f"post:{self.post_id}")
            if self.reply_to_id:
                embed.title = "💬 Resposta a um comentário"

            # Envia o comentário. Primeiro tenta como resposta anexada
            # ao post/comentário. Se responder falhar (é o que acontecia
            # com mensagem de webhook), envia como mensagem normal no
            # canal — o importante é o comentário APARECER.
            msg_comentario = None
            erro_envio = None
            try:
                if msg_alvo is not None:
                    msg_comentario = await canal.send(embed=embed, reference=msg_alvo)
                else:
                    msg_comentario = await canal.send(embed=embed)
            except Exception as e:
                erro_envio = e
                print(f"[comentario] reply falhou: {e!r}")
                try:
                    msg_comentario = await canal.send(embed=embed)
                except Exception as e2:
                    print(f"[comentario] send normal também falhou: {e2!r}")
                    raise

            # Salva o comentário e dá a ele o botão Responder.
            dados = carregar()
            post = pegar_post(dados, self.post_id)
            post.setdefault("comentarios", []).append({
                "autor": autor, "texto": self.texto.value,
                "em": int(time.time()),
                "msg_id": str(msg_comentario.id) if msg_comentario else None,
                "resposta_a": self.reply_to_id,
            })
            salvar(dados)
            if msg_comentario is not None:
                try:
                    await msg_comentario.edit(view=ResponderView(self.post_id, msg_comentario.id))
                except Exception as e:
                    print(f"[comentario] não consegui colocar o botão Responder: {e!r}")

            # Atualiza o contador de comentários no post original.
            try:
                msg_original = await canal.fetch_message(int(self.post_id))
                await msg_original.edit(view=PostView(self.post_id, interaction.guild_id))
            except Exception as e:
                print(f"[comentario] não consegui atualizar o contador: {e!r}")

            await interaction.followup.send("Comentário publicado! ✅", ephemeral=True)
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[comentario] ERRO: {e!r}")
            try:
                await interaction.followup.send(
                    f"Não consegui publicar o comentário: {e}", ephemeral=True
                )
            except Exception:
                pass


# ---------- Janela para escrever o post ----------

class PostModal(discord.ui.Modal, title="Novo post"):
    texto = discord.ui.TextInput(
        label="Texto do post", style=discord.TextStyle.paragraph, max_length=4000,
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
                    description=(cabecalho if primeiro else "") + parte, color=conta["cor"],
                )
                if primeiro:
                    embed.set_thumbnail(url=foto_url)
                arquivo = None
                if ultimo and self.imagem:
                    arquivo = await self.imagem.to_file()
                    embed.set_image(url=f"attachment://{arquivo.filename}")
                conteudo = " ".join(mencoes) if (primeiro and mencoes) else None
                if webhook is not None:
                    ultima_msg = await webhook.send(
                        username=titulo_conta(conta), avatar_url=foto_url,
                        content=conteudo, embed=embed, file=arquivo, wait=True,
                    )
                else:
                    ultima_msg = await canal.send(content=conteudo, embed=embed, file=arquivo)
        except discord.Forbidden:
            await interaction.followup.send(
                "Não tenho permissão para enviar mensagens nesse canal.", ephemeral=True
            )
            return
        if ultima_msg is not None:
            dados = carregar()
            post = pegar_post(dados, ultima_msg.id)
            post["autor_id"] = str(uid)
            post["guild_id"] = str(gid)
            post["canal_id"] = str(canal.id)
            salvar(dados)
            try:
                await ultima_msg.edit(view=PostView(ultima_msg.id, gid))
            except Exception:
                pass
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
                content="Sua conta foi excluída. Seus posts antigos continuam no canal.", view=None,
            )
        else:
            await interaction.response.edit_message(content="Você já não tem conta.", view=None)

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


@tree.command(name="configurar-emojis", description="(Admin) Troca os emojis dos botões pelos do servidor")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    curtir="Emoji de curtir, ex.: <:nome:123> ou 👍",
    descurtir="Emoji de não gostei, ex.: <:nome:123> ou 👎",
    compartilhar="Emoji de compartilhar, ex.: <:nome:123> ou 🔗",
    comentar="Emoji de comentar, ex.: <:nome:123> ou 💬",
)
async def configurar_emojis(
    interaction: discord.Interaction,
    curtir: Optional[str] = None,
    descurtir: Optional[str] = None,
    compartilhar: Optional[str] = None,
    comentar: Optional[str] = None,
):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("Só a administração pode usar.", ephemeral=True)
        return
    dados = carregar()
    config = pegar_config(dados, interaction.guild_id)
    if curtir:
        config["emoji_curtir"] = curtir.strip()
    if descurtir:
        config["emoji_descurtir"] = descurtir.strip()
    if compartilhar:
        config["emoji_compartilhar"] = compartilhar.strip()
    if comentar:
        config["emoji_comentar"] = comentar.strip()
    salvar(dados)
    atual = (
        f"Curtir: {config.get('emoji_curtir', '👍')}\n"
        f"Não gostei: {config.get('emoji_descurtir', '👎')}\n"
        f"Compartilhar: {config.get('emoji_compartilhar', '🔗')}\n"
        f"Comentar: {config.get('emoji_comentar', '💬')}\n\n"
        "Vale a partir dos próximos posts. Posts antigos continuam com os emojis de quando foram criados."
    )
    await interaction.response.send_message(
        f"Emojis atualizados! ✅\n\n{atual}", ephemeral=True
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
        "nome": nome, "usuario": usuario, "cor": cor_int, "bio": bio or "",
        "foto": foto_url, "posts": 0, "criada_em": int(time.time()),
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
        msg = "Você ainda não tem conta. Use /criar-conta!" if alvo.id == interaction.user.id else f"{alvo.display_name} ainda não tem conta."
        await interaction.response.send_message(msg, ephemeral=True)
        return
    await interaction.response.send_message(embed=embed_conta(c, alvo), ephemeral=True)


@tree.command(name="editar-conta", description="Edita sua conta do SixDegrees")
@app_commands.guild_only()
@app_commands.describe(
    nome="Novo nome", usuario="Novo @, sem o @",
    cor="Nova cor da barra, em hexadecimal. Ex.: #1DA1F2", bio="Nova bio",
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
        await interaction.response.send_message("Você ainda não tem conta. Use /criar-conta!", ephemeral=True)
        return
    if not any([nome, usuario, cor, bio, foto, remover_foto]):
        await interaction.response.send_message("Escolha pelo menos uma coisa para mudar.", ephemeral=True)
        return
    if nome:
        c["nome"] = nome.strip()
    if usuario:
        usuario = limpar_usuario(usuario)
        if not usuario_valido(usuario):
            await interaction.response.send_message("O @ só pode ter letras, números, ponto e underline, sem espaços.", ephemeral=True)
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
            await interaction.response.send_message("A foto precisa ser uma imagem (PNG, JPG, GIF ou WebP).", ephemeral=True)
            return
        c["foto"] = foto.url
    elif remover_foto:
        c["foto"] = ""
    salvar(dados)
    await interaction.response.send_message("Conta atualizada! ✅", embed=embed_conta(c, interaction.user), ephemeral=True)


@tree.command(name="excluir-conta", description="Apaga a sua conta do SixDegrees")
@app_commands.guild_only()
async def excluir_conta(interaction: discord.Interaction):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message("Você ainda não tem conta.", ephemeral=True)
        return
    await interaction.response.send_message(
        "Tem certeza? Isso apaga sua conta do SixDegrees. Seus posts antigos continuam no canal.",
        view=ConfirmExcluirView(), ephemeral=True,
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
        await interaction.response.send_message("Você precisa criar sua conta primeiro com /criar-conta.", ephemeral=True)
        return
    await interaction.response.send_modal(PostModal(imagem, mencionar_pessoa, mencionar_cargo))


@bot.event
async def on_ready():
    # Views genéricas com custom_id fixo: atendem qualquer post/comentário,
    # mesmo depois de reinício, mesmo que o dados.json tenha sumido.
    # (Os views antigos, com custom_id por post, morriam no restart.)
    try:
        bot.add_view(GenericPostView())
    except Exception:
        pass
    try:
        bot.add_view(GenericResponderView())
    except Exception:
        pass
    # Compatibilidade: re-registra também os posts salvos, se houver.
    dados = carregar()
    for post_id, post in list(dados.get("posts", {}).items()):
        try:
            bot.add_view(PostView(post_id, post.get("guild_id")))
        except Exception:
            pass
    await tree.sync()
    print(f"Bot online como {bot.user}")


def iniciar_keep_alive():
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
