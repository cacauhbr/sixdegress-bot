"""
Bot SixDegrees para Discord — versão completa

Instalar:  pip install -U discord.py
Rodar:     DISCORD_TOKEN="seu_token" python bot_sixdegrees.py

TODAS as respostas do bot são embeds. Nada de mensagem de texto solta.

Comandos:
  /ajuda         explica tudo, comando por comando, incluindo a cor
  /ping          mostra se o bot está online e a latência em ms
  /criar-conta   cria a sua conta (Nome, @usuario, cor, bio, foto)
  /conta         mostra a sua conta (ou a de outra pessoa)
  /editar-conta  muda nome, @usuario, cor, bio ou foto
  /excluir-conta apaga a sua conta (com confirmação)
  /post          escreve um post (pode mencionar pessoa ou cargo)
  /canal         (admin) define o canal dos posts e cria o webhook
  /configurar-emojis (admin) troca os emojis dos botões pelos do servidor
  /backup        (admin) força agora o backup das contas no GitHub

Conta: "Nome da Pessoa — @nomedeusuario"  Ex.: Carlos Santana — @ocarlosantanaa
Foto: só da conta SixDegrees. Sem foto, usa o avatar do Discord.

PERSISTÊNCIA DAS CONTAS — por que elas sumiam:
  O Render grátis apaga o arquivo dados.json a cada redeploy/restart.
  Por isso todo mundo tinha que criar a conta de novo.
  Agora o bot faz backup automático do dados.json numa branch
  separada no GitHub, "dados-backup" — que NÃO dispara deploy no
  Render, porque o Render só observa a branch principal.
  Na inicialização, se o dados.json local estiver vazio ou sumido,
  o bot restaura o backup do GitHub.
  Para ativar, crie um token no GitHub e coloque no Render:
    GitHub > Settings > Developer settings > Personal access tokens
    > Tokens (classic) > Generate new token, marque "repo"
    Render > seu serviço > Environment > GITHUB_TOKEN = o token
    (opcional: GITHUB_REPO = cacauhbr/sixdegress-bot, já é o padrão)
  Sem o token o bot funciona normal, mas as contas podem sumir
  num redeploy. Com o token, use /backup uma vez para testar.
"""

import base64
import json
import os
import threading
import time
import traceback
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional

import discord
from discord import app_commands

TOKEN = os.getenv("DISCORD_TOKEN")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO = os.getenv("GITHUB_REPO", "cacauhbr/sixdegress-bot")
GITHUB_BRANCH = "dados-backup"
EMOJI_SIXDEGREES = "<:SixDegrees:1533587221523726486>"
ARQUIVO_DADOS = "dados.json"
COR_PADRAO = 0x2B2D31
LIMITE_TEXTO = 3800
MSG_COR_INVALIDA = "Cor inválida. Use o formato hexadecimal, ex.: #1DA1F2"
INICIO = time.time()
_ultimo_backup = 0
_restaurado = False


# ---------- Embeds: tudo que o bot fala é embed ----------

def embed_msg(titulo: str, descricao: str, cor: int = COR_PADRAO,
              thumb: Optional[str] = None, rodape: Optional[str] = None) -> discord.Embed:
    e = discord.Embed(title=titulo, description=descricao, color=cor)
    if thumb:
        e.set_thumbnail(url=thumb)
    if rodape:
        e.set_footer(text=rodape)
    return e


def embed_erro(descricao: str) -> discord.Embed:
    return embed_msg("❌ Não deu certo", descricao, cor=0xED4245)


def embed_ok(titulo: str, descricao: str, cor: int = COR_PADRAO) -> discord.Embed:
    return embed_msg(f"✅ {titulo}", descricao, cor=cor)


# ---------- Dados + backup no GitHub ----------

def _github_request(method: str, url: str, payload=None):
    req = urllib.request.Request(url, method=method)
    req.add_header("Authorization", f"token {GITHUB_TOKEN}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "SixDegrees-Bot")
    data = json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data=data, timeout=15) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        print(f"[backup] erro de rede: {e!r}")
        return 0, {}


def _garantir_branch_backup():
    status, _ = _github_request("GET", f"https://api.github.com/repos/{GITHUB_REPO}/branches/{GITHUB_BRANCH}")
    if status == 200:
        return True
    # Cria a branch a partir da principal.
    status, main = _github_request("GET", f"https://api.github.com/repos/{GITHUB_REPO}/branches/main")
    sha = main.get("commit", {}).get("sha") if isinstance(main, dict) else None
    if not sha:
        status, main = _github_request("GET", f"https://api.github.com/repos/{GITHUB_REPO}/branches/master")
        sha = main.get("commit", {}).get("sha") if isinstance(main, dict) else None
    if not sha:
        return False
    status, _ = _github_request("POST", f"https://api.github.com/repos/{GITHUB_REPO}/git/refs",
                                {"ref": f"refs/heads/{GITHUB_BRANCH}", "sha": sha})
    return status in (200, 201, 422)


def backup_github(dados: dict, forcar: bool = False) -> bool:
    """Envia o dados.json para a branch dados-backup no GitHub."""
    global _ultimo_backup
    if not GITHUB_TOKEN:
        return False
    agora = time.time()
    if not forcar and agora - _ultimo_backup < 120:
        return False
    _ultimo_backup = agora
    try:
        if not _garantir_branch_backup():
            print("[backup] não consegui criar/ver a branch de backup")
            return False
        conteudo = base64.b64encode(
            json.dumps(dados, ensure_ascii=False, indent=2).encode()
        ).decode()
        status, atual = _github_request(
            "GET", f"https://api.github.com/repos/{GITHUB_REPO}/contents/dados.json?ref={GITHUB_BRANCH}")
        sha = atual.get("sha") if isinstance(atual, dict) else None
        payload = {"message": "Backup automático das contas SixDegrees",
                   "content": conteudo, "branch": GITHUB_BRANCH}
        if sha:
            payload["sha"] = sha
        status, _ = _github_request(
            "PUT", f"https://api.github.com/repos/{GITHUB_REPO}/contents/dados.json", payload)
        ok = status in (200, 201)
        print(f"[backup] GitHub: {'ok' if ok else f'falhou ({status})'}")
        return ok
    except Exception as e:
        print(f"[backup] erro: {e!r}")
        traceback.print_exc()
        return False


def tentar_restaurar():
    """Se o dados.json local sumiu/vazio, baixa o backup do GitHub."""
    global _restaurado
    if _restaurado:
        return
    _restaurado = True
    try:
        if os.path.exists(ARQUIVO_DADOS) and os.path.getsize(ARQUIVO_DADOS) > 10:
            with open(ARQUIVO_DADOS, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("contas"):
                return
    except Exception:
        pass
    try:
        url = f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/dados.json"
        req = urllib.request.Request(url, headers={"User-Agent": "SixDegrees-Bot"})
        with urllib.request.urlopen(req, timeout=15) as r:
            texto = r.read().decode()
        d = json.loads(texto)
        if isinstance(d, dict) and d.get("contas"):
            with open(ARQUIVO_DADOS, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)
            print(f"[backup] contas restauradas do GitHub: {sum(len(v) for v in d['contas'].values())} contas")
    except Exception as e:
        print(f"[backup] nada para restaurar: {e!r}")


def carregar() -> dict:
    try:
        with open(ARQUIVO_DADOS, encoding="utf-8") as f:
            dados = json.load(f)
    except FileNotFoundError:
        tentar_restaurar()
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
    # Backup em segundo plano, sem travar o bot. Só se houver token.
    if GITHUB_TOKEN:
        threading.Thread(target=backup_github, args=(dict(dados),), daemon=True).start()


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
    post.setdefault("nomes", {})[str(user.id)] = titulo_conta(conta) if conta else user.display_name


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


def uptime_texto() -> str:
    s = int(time.time() - INICIO)
    h, resto = divmod(s, 3600)
    m, s = divmod(resto, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


# ---------- Webhook ----------

async def pegar_webhook(canal: discord.TextChannel) -> Optional[discord.Webhook]:
    try:
        for wh in await canal.webhooks():
            if wh.name == "SixDegrees" and wh.user and wh.user.id == canal.guild.me.id:
                return wh
        return await canal.create_webhook(name="SixDegrees")
    except (discord.Forbidden, discord.HTTPException):
        return None


# ---------- Embeds de conta, ajuda, interações ----------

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


def embeds_ajuda() -> list[discord.Embed]:
    e1 = discord.Embed(
        title=f"{EMOJI_SIXDEGREES} SixDegrees — Como funciona",
        description=(
            "Uma rede dentro do Discord. Você cria uma conta com seu nome e @, "
            "e posta no canal definido pela administração. Cada post sai com "
            "seu nome e sua foto, pelo webhook do SixDegrees."),
        color=COR_PADRAO,
    )
    e1.add_field(
        name="1️⃣ Criar sua conta — /criar-conta",
        value=(
            "• **nome:** seu nome, ex.: Carlos Santana\n"
            "• **usuario:** seu @ sem o @, ex.: ocarlosantanaa\n"
            "• **cor:** opcional, em hexadecimal, ex.: #1DA1F2\n"
            "• **bio:** opcional, uma frase sobre você\n"
            "• **foto:** opcional, sua foto de perfil da conta. Sem foto, usa seu avatar do Discord."),
        inline=False)
    e1.add_field(
        name="2️⃣ Criar um post — /post",
        value=(
            "Escreva o texto na janela que abrir. Pode anexar uma imagem.\n"
            "Para marcar alguém, preencha **mencionar_pessoa** ou **mencionar_cargo** — "
            "o post mostra “Menciona: @fulano” e a pessoa/cargo recebe a notificação."),
        inline=False)
    e1.add_field(
        name="3️⃣ Botões do post",
        value=(
            "👍 **Curtir** e 👎 **Não gostei** — toque de novo para tirar o voto.\n"
            "🔗 **Compartilhar** — só o emoji + número, só conta o clique, não manda para ninguém.\n"
            "💬 **Comentar** — o comentário sai grudado no post, visível no canal. "
            "Cada comentário tem **Responder** para comentar o comentário.\n"
            "👀 **Ver** — só o autor do post e a administração veem quem curtiu, "
            "não gostou, compartilhou e comentou."),
        inline=False)

    e2 = discord.Embed(
        title="🎨 A cor — para que serve, onde colocar, onde aparece",
        description=(
            "A cor serve para personalizar a sua conta: cada pessoa tem a sua, "
            "e ela aparece em tudo que é seu no SixDegrees."),
        color=COR_PADRAO,
    )
    e2.add_field(
        name="Onde colocar a cor",
        value=(
            "No campo **cor** do **/criar-conta** ou do **/editar-conta**.\n"
            "Use o formato hexadecimal com 6 letras/números, com ou sem #.\n"
            "Exemplos: `#1DA1F2` (azul), `#FF0000` (vermelho), `#00FF7F` (verde), "
            "`#FFD700` (dourado). Se você não colocar nada, fica o cinza padrão `#2B2D31`."),
        inline=False)
    e2.add_field(
        name="Onde a cor aparece",
        value=(
            "• Na **barra colorida do lado esquerdo** de cada post seu e da sua conta.\n"
            "• No embed da sua conta, no campo “Cor da barra”.\n"
            "• No embed dos seus comentários, com a mesma cor do seu post.\n"
            "Ela NÃO muda o nome, a foto, nem o texto — só a barra lateral do embed."),
        inline=False)
    e2.add_field(
        name="Como trocar depois",
        value="Use **/editar-conta** e preencha só o campo **cor**. Os posts antigos não mudam de cor, só os novos.",
        inline=False)

    e3 = discord.Embed(
        title="📋 Todos os comandos",
        description="O que cada comando faz, em ordem:",
        color=COR_PADRAO,
    )
    e3.add_field(name="/ajuda", value="Mostra este guia completo.", inline=False)
    e3.add_field(name="/ping", value="Mostra se o bot está online e a latência em milissegundos (ms). Se responder, o bot está funcionando.", inline=False)
    e3.add_field(name="/criar-conta", value="Cria sua conta: nome, @usuario, cor, bio e foto.", inline=False)
    e3.add_field(name="/conta", value="Mostra a sua conta ou a de outra pessoa. Sem ninguém, mostra a sua.", inline=False)
    e3.add_field(name="/editar-conta", value="Muda nome, @, cor, bio ou foto. Preencha só o que quer mudar.", inline=False)
    e3.add_field(name="/excluir-conta", value="Apaga sua conta. Pede confirmação antes. Seus posts antigos continuam no canal.", inline=False)
    e3.add_field(name="/post", value="Publica um post no canal do SixDegrees, com imagem e menção opcionais.", inline=False)
    e3.add_field(name="/canal  (admin)", value="Define o canal dos posts e cria o webhook do SixDegrees nesse canal.", inline=False)
    e3.add_field(name="/configurar-emojis  (admin)", value="Troca os emojis dos botões pelos emojis do servidor.", inline=False)
    e3.add_field(name="/backup  (admin)", value="Força agora o backup das contas no GitHub e mostra se o backup está ativado.", inline=False)
    return [e1, e2, e3]


def embed_interacoes(post: dict) -> discord.Embed:
    comentarios = post.get("comentarios", []) or []
    texto = "Ninguém ainda."
    if comentarios:
        texto = "\n".join(f"• {c.get('autor', '?')}: {str(c.get('texto', ''))[:100]}" for c in comentarios)
    embed = discord.Embed(title="👀 Quem interagiu com este post", color=COR_PADRAO)
    embed.add_field(name=f"👍 Curtiram ({len(post.get('curtidas', []))})", value=nome_de_lista(post, "curtidas"), inline=False)
    embed.add_field(name=f"👎 Não gostaram ({len(post.get('descurtidas', []))})", value=nome_de_lista(post, "descurtidas"), inline=False)
    embed.add_field(name=f"🔗 Compartilharam ({len(post.get('compartilhamentos', []))})", value=nome_de_lista(post, "compartilhamentos"), inline=False)
    embed.add_field(name=f"💬 Comentaram ({len(comentarios)})", value=texto, inline=False)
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
        self.btn_curtir = discord.ui.Button(emoji=parse_emoji(config.get("emoji_curtir"), "👍"), label=self.rotulo_curtir, style=discord.ButtonStyle.secondary, custom_id="like")
        self.btn_curtir.callback = self.curtir
        self.add_item(self.btn_curtir)
        self.btn_descurtir = discord.ui.Button(emoji=parse_emoji(config.get("emoji_descurtir"), "👎"), label=self.rotulo_descurtir, style=discord.ButtonStyle.secondary, custom_id="dislike")
        self.btn_descurtir.callback = self.descurtir
        self.add_item(self.btn_descurtir)
        self.btn_compartilhar = discord.ui.Button(emoji=parse_emoji(config.get("emoji_compartilhar"), "🔗"), label=self.rotulo_compartilhar, style=discord.ButtonStyle.secondary, custom_id="share")
        self.btn_compartilhar.callback = self.compartilhar
        self.add_item(self.btn_compartilhar)
        self.btn_comentar = discord.ui.Button(emoji=parse_emoji(config.get("emoji_comentar"), "💬"), label=self.rotulo_comentar, style=discord.ButtonStyle.secondary, custom_id="comment")
        self.btn_comentar.callback = self.comentar
        self.add_item(self.btn_comentar)
        self.btn_ver = discord.ui.Button(emoji="👀", label="Ver", style=discord.ButtonStyle.secondary, custom_id="view")
        self.btn_ver.callback = self.ver_interacoes
        self.add_item(self.btn_ver)

    def atualizar_rotulos(self):
        post = pegar_post(carregar(), self.post_id)
        self.rotulo_curtir = str(len(post.get("curtidas", [])))
        self.rotulo_descurtir = str(len(post.get("descurtidas", [])))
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
        registrar_nome(post, interaction.user, pegar_conta(dados, interaction.guild_id, interaction.user.id))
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
        if interaction.message is not None:
            self.post_id = str(interaction.message.id)
        dados = carregar()
        post = pegar_post(dados, self.post_id)
        registrar_nome(post, interaction.user, pegar_conta(dados, interaction.guild_id, interaction.user.id))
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
        await interaction.response.send_message(embed=embed_msg("🔗 Compartilhar", msg), ephemeral=True)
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
            await interaction.response.send_message(embed=embed_erro("Só o autor do post e a administração podem ver quem interagiu."), ephemeral=True)
            return
        await interaction.response.send_message(embed=embed_interacoes(post), ephemeral=True)


class GenericPostView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for emoji, label, cid, cb in [
            ("👍", "0", "like", self.curtir), ("👎", "0", "dislike", self.descurtir),
            ("🔗", "0", "share", self.compartilhar), ("💬", "0", "comment", self.comentar),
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
        btn = discord.ui.Button(emoji="💬", label="Responder", style=discord.ButtonStyle.secondary, custom_id="reply")
        btn.callback = self.responder
        self.add_item(btn)

    async def responder(self, interaction: discord.Interaction):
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
    def __init__(self, post_id, comment_msg_id):
        super().__init__(timeout=None)
        self.post_id = str(post_id)
        self.comment_msg_id = str(comment_msg_id)
        btn = discord.ui.Button(emoji="💬", label="Responder", style=discord.ButtonStyle.secondary, custom_id="reply")
        btn.callback = self.responder
        self.add_item(btn)

    async def responder(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CommentModal(self.post_id, reply_to_id=self.comment_msg_id))


class CommentModal(discord.ui.Modal, title="Comentar"):
    texto = discord.ui.TextInput(label="Seu comentário", style=discord.TextStyle.paragraph, max_length=1000)

    def __init__(self, post_id, reply_to_id=None):
        super().__init__()
        self.post_id = str(post_id)
        self.reply_to_id = str(reply_to_id) if reply_to_id else None

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            dados = carregar()
            conta = pegar_conta(dados, interaction.guild_id, interaction.user.id)
            autor = titulo_conta(conta) if conta else interaction.user.display_name
            cor = conta["cor"] if conta else COR_PADRAO
            foto = foto_da_conta(conta, interaction.user) if conta else interaction.user.display_avatar.url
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
            embed = discord.Embed(description=self.texto.value, color=cor)
            embed.set_author(name=autor, icon_url=foto)
            embed.set_footer(text=f"post:{self.post_id}")
            if self.reply_to_id:
                embed.title = "💬 Resposta a um comentário"
            msg_comentario = None
            webhook = await pegar_webhook(canal)
            try:
                if webhook is not None:
                    msg_comentario = await webhook.send(username=autor, avatar_url=foto, embed=embed, wait=True)
                elif msg_alvo is not None:
                    msg_comentario = await canal.send(embed=embed, reference=msg_alvo)
                else:
                    msg_comentario = await canal.send(embed=embed)
            except Exception as e:
                print(f"[comentario] webhook falhou: {e!r}")
                msg_comentario = await canal.send(embed=embed)
            dados = carregar()
            post = pegar_post(dados, self.post_id)
            post.setdefault("comentarios", []).append({
                "autor": autor, "texto": self.texto.value, "em": int(time.time()),
                "msg_id": str(msg_comentario.id) if msg_comentario else None, "resposta_a": self.reply_to_id,
            })
            salvar(dados)
            if msg_comentario is not None:
                try:
                    await msg_comentario.edit(view=ResponderView(self.post_id, msg_comentario.id))
                except Exception:
                    try:
                        if webhook is not None:
                            await webhook.edit_message(msg_comentario.id, view=ResponderView(self.post_id, msg_comentario.id))
                    except Exception as e2:
                        print(f"[comentario] botão Responder: {e2!r}")
            try:
                msg_original = await canal.fetch_message(int(self.post_id))
                await msg_original.edit(view=PostView(self.post_id, interaction.guild_id))
            except Exception as e:
                print(f"[comentario] contador: {e!r}")
            await interaction.followup.send(embed=embed_ok("Comentário publicado", "Seu comentário já está visível no canal, grudado no post."), ephemeral=True)
        except Exception as e:
            traceback.print_exc()
            print(f"[comentario] ERRO: {e!r}")
            try:
                await interaction.followup.send(embed=embed_erro(f"Não consegui publicar o comentário: {e}"), ephemeral=True)
            except Exception:
                pass


# ---------- Janela para escrever o post ----------

class PostModal(discord.ui.Modal, title="Novo post"):
    texto = discord.ui.TextInput(label="Texto do post", style=discord.TextStyle.paragraph, max_length=4000)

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
            await interaction.response.send_message(embed=embed_erro("Você precisa criar sua conta primeiro com /criar-conta."), ephemeral=True)
            return
        canal_id = dados["canais"].get(str(gid))
        canal = interaction.guild.get_channel(canal_id) if canal_id else None
        if canal is None:
            await interaction.response.send_message(embed=embed_erro("A administração ainda não definiu o canal dos posts. Peça para usarem /canal."), ephemeral=True)
            return
        partes = dividir(self.texto.value)
        if not partes:
            await interaction.response.send_message(embed=embed_erro("O texto está vazio."), ephemeral=True)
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
                embed = discord.Embed(description=(cabecalho if primeiro else "") + parte, color=conta["cor"])
                if primeiro:
                    embed.set_thumbnail(url=foto_url)
                arquivo = None
                if ultimo and self.imagem:
                    arquivo = await self.imagem.to_file()
                    embed.set_image(url=f"attachment://{arquivo.filename}")
                conteudo = " ".join(mencoes) if (primeiro and mencoes) else None
                if webhook is not None:
                    ultima_msg = await webhook.send(username=titulo_conta(conta), avatar_url=foto_url, content=conteudo, embed=embed, file=arquivo, wait=True)
                else:
                    ultima_msg = await canal.send(content=conteudo, embed=embed, file=arquivo)
        except discord.Forbidden:
            await interaction.followup.send(embed=embed_erro("Não tenho permissão para enviar mensagens nesse canal. O bot precisa de Ver Canal e Enviar Mensagens."), ephemeral=True)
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
        await interaction.followup.send(embed=embed_ok("Post publicado", "Seu post já está no canal, com seu nome e sua foto."), ephemeral=True)


# ---------- Confirmação de exclusão ----------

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
            await interaction.response.edit_message(embed=embed_msg("Conta excluída", "Sua conta foi excluída. Seus posts antigos continuam no canal."), view=None)
        else:
            await interaction.response.edit_message(embed=embed_erro("Você já não tem conta."), view=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancelar(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=embed_msg("Exclusão cancelada", "Sua conta continua normal."), view=None)


# ---------- Bot e comandos ----------

intents = discord.Intents.default()
bot = discord.Client(intents=intents)
tree = app_commands.CommandTree(bot)


@tree.command(name="ajuda", description="Mostra o guia completo do SixDegrees: comandos, cor, conta e posts")
@app_commands.guild_only()
async def ajuda(interaction: discord.Interaction):
    await interaction.response.send_message(embeds=embeds_ajuda(), ephemeral=True)


@tree.command(name="ping", description="Mostra se o bot está online e a latência em milissegundos")
@app_commands.guild_only()
async def ping(interaction: discord.Interaction):
    lat = round(bot.latency * 1000) if bot.latency else 0
    embed = discord.Embed(title="🏓 Pong!", description="O bot está funcionando normalmente.", color=0x57F287)
    embed.add_field(name="Latência", value=f"{lat} ms", inline=True)
    embed.add_field(name="Status", value="✅ Online", inline=True)
    embed.add_field(name="Tempo ligado", value=uptime_texto(), inline=True)
    embed.set_footer(text="Se o /ping responder, o bot está no ar. Se não responder, veja o Render.")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="canal", description="Define o canal onde os posts serão enviados e cria o webhook (admin)")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def definir_canal(interaction: discord.Interaction, canal: discord.TextChannel):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(embed=embed_erro("Só a administração pode usar este comando."), ephemeral=True)
        return
    dados = carregar()
    dados["canais"][str(interaction.guild_id)] = canal.id
    salvar(dados)
    webhook = await pegar_webhook(canal)
    extra = "Webhook do SixDegrees criado nesse canal ✅" if webhook is not None else "⚠️ Não consegui criar o webhook nesse canal (falta a permissão Gerenciar Webhooks). Os posts ainda vão sair, mas enviados pelo bot."
    await interaction.response.send_message(embed=embed_ok("Canal definido", f"Os posts agora vão para {canal.mention}.\n\n{extra}"), ephemeral=True)


@tree.command(name="configurar-emojis", description="Troca os emojis dos botões pelos emojis do servidor (admin)")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(curtir="Emoji de curtir, ex.: <:nome:123> ou 👍", descurtir="Emoji de não gostei, ex.: <:nome:123> ou 👎", compartilhar="Emoji de compartilhar, ex.: <:nome:123> ou 🔗", comentar="Emoji de comentar, ex.: <:nome:123> ou 💬")
async def configurar_emojis(interaction: discord.Interaction, curtir: Optional[str] = None, descurtir: Optional[str] = None, compartilhar: Optional[str] = None, comentar: Optional[str] = None):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(embed=embed_erro("Só a administração pode usar este comando."), ephemeral=True)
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
    atual = (f"Curtir: {config.get('emoji_curtir', '👍')}\nNão gostei: {config.get('emoji_descurtir', '👎')}\n"
             f"Compartilhar: {config.get('emoji_compartilhar', '🔗')}\nComentar: {config.get('emoji_comentar', '💬')}\n\n"
             "Vale a partir dos próximos posts. Posts antigos continuam com os emojis de quando foram criados.")
    await interaction.response.send_message(embed=embed_ok("Emojis atualizados", atual), ephemeral=True)


@tree.command(name="backup", description="Força agora o backup das contas no GitHub e mostra o status (admin)")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
async def backup_cmd(interaction: discord.Interaction):
    if not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message(embed=embed_erro("Só a administração pode usar este comando."), ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    if not GITHUB_TOKEN:
        await interaction.followup.send(embed=embed_erro(
            "Backup DESATIVADO: falta o GITHUB_TOKEN no Render.\n\n"
            "Crie um token no GitHub (Settings > Developer settings > Personal access tokens > Tokens (classic), marque 'repo') "
            "e coloque no Render, em Environment, como GITHUB_TOKEN. Depois use /backup de novo."), ephemeral=True)
        return
    dados = carregar()
    total = sum(len(v) for v in dados.get("contas", {}).values())
    ok = backup_github(dados, forcar=True)
    texto = (f"Contas salvas agora: **{total}**\nRepositório: `{GITHUB_REPO}`\nBranch de backup: `{GITHUB_BRANCH}`\n"
             f"Resultado: {'✅ Backup enviado para o GitHub' if ok else '❌ Falhou — veja os Logs do Render'}")
    await interaction.followup.send(embed=embed_msg("💾 Backup das contas", texto), ephemeral=True)


@tree.command(name="criar-conta", description="Cria sua conta no SixDegrees: nome, @usuario, cor, bio e foto")
@app_commands.guild_only()
@app_commands.describe(nome="Seu nome, ex.: Carlos Santana", usuario="Seu @, sem o @, ex.: ocarlosantanaa", cor="Cor da barra dos seus posts, em hexadecimal. Ex.: #1DA1F2", bio="Uma frase sobre você (opcional)", foto="Foto de perfil da sua conta (opcional — senão usa seu avatar do Discord)")
async def criar_conta(interaction: discord.Interaction, nome: app_commands.Range[str, 2, 50], usuario: app_commands.Range[str, 2, 32], cor: Optional[str] = None, bio: app_commands.Range[str, 1, 200] = None, foto: Optional[discord.Attachment] = None):
    dados = carregar()
    gid, uid = interaction.guild_id, interaction.user.id
    if pegar_conta(dados, gid, uid):
        await interaction.response.send_message(embed=embed_erro("Você já tem uma conta! Use /editar-conta para mudar alguma coisa."), ephemeral=True)
        return
    nome = nome.strip()
    usuario = limpar_usuario(usuario)
    if not usuario_valido(usuario):
        await interaction.response.send_message(embed=embed_erro("O @ só pode ter letras, números, ponto e underline, sem espaços."), ephemeral=True)
        return
    if usuario_em_uso(dados, gid, usuario):
        await interaction.response.send_message(embed=embed_erro("Esse @ já está em uso."), ephemeral=True)
        return
    cor_int = COR_PADRAO
    if cor:
        cor_int = ler_cor(cor)
        if cor_int is None:
            await interaction.response.send_message(embed=embed_erro(MSG_COR_INVALIDA), ephemeral=True)
            return
    foto_url = ""
    if foto is not None:
        if not foto_eh_imagem(foto):
            await interaction.response.send_message(embed=embed_erro("A foto precisa ser uma imagem (PNG, JPG, GIF ou WebP)."), ephemeral=True)
            return
        foto_url = foto.url
    conta_nova = {"nome": nome, "usuario": usuario, "cor": cor_int, "bio": bio or "", "foto": foto_url, "posts": 0, "criada_em": int(time.time())}
    dados["contas"].setdefault(str(gid), {})[str(uid)] = conta_nova
    salvar(dados)
    await interaction.response.send_message(embed=embed_ok("Conta criada!", "Sua conta já está pronta. Use /post para publicar e /conta para ver como ela ficou."), ephemeral=True)
    await interaction.followup.send(embed=embed_conta(conta_nova, interaction.user), ephemeral=True)


@tree.command(name="conta", description="Mostra uma conta do SixDegrees: a sua ou a de outra pessoa")
@app_commands.guild_only()
@app_commands.describe(usuario="De quem ver a conta (padrão: a sua)")
async def ver_conta(interaction: discord.Interaction, usuario: Optional[discord.Member] = None):
    alvo = usuario or interaction.user
    c = pegar_conta(carregar(), interaction.guild_id, alvo.id)
    if c is None:
        msg = "Você ainda não tem conta. Use /criar-conta!" if alvo.id == interaction.user.id else f"{alvo.display_name} ainda não tem conta."
        await interaction.response.send_message(embed=embed_erro(msg), ephemeral=True)
        return
    await interaction.response.send_message(embed=embed_conta(c, alvo), ephemeral=True)


@tree.command(name="editar-conta", description="Edita sua conta: muda nome, @usuario, cor, bio ou foto")
@app_commands.guild_only()
@app_commands.describe(nome="Novo nome", usuario="Novo @, sem o @", cor="Nova cor da barra, em hexadecimal. Ex.: #1DA1F2", bio="Nova bio", foto="Nova foto de perfil (substitui a atual)", remover_foto="Marca para voltar a usar seu avatar do Discord")
async def editar_conta(interaction: discord.Interaction, nome: app_commands.Range[str, 2, 50] = None, usuario: app_commands.Range[str, 2, 32] = None, cor: Optional[str] = None, bio: app_commands.Range[str, 1, 200] = None, foto: Optional[discord.Attachment] = None, remover_foto: bool = False):
    dados = carregar()
    gid, uid = interaction.guild_id, interaction.user.id
    c = pegar_conta(dados, gid, uid)
    if c is None:
        await interaction.response.send_message(embed=embed_erro("Você ainda não tem conta. Use /criar-conta!"), ephemeral=True)
        return
    if not any([nome, usuario, cor, bio, foto, remover_foto]):
        await interaction.response.send_message(embed=embed_erro("Escolha pelo menos uma coisa para mudar."), ephemeral=True)
        return
    if nome:
        c["nome"] = nome.strip()
    if usuario:
        usuario = limpar_usuario(usuario)
        if not usuario_valido(usuario):
            await interaction.response.send_message(embed=embed_erro("O @ só pode ter letras, números, ponto e underline, sem espaços."), ephemeral=True)
            return
        if usuario_em_uso(dados, gid, usuario, ignorar_user=uid):
            await interaction.response.send_message(embed=embed_erro("Esse @ já está em uso."), ephemeral=True)
            return
        c["usuario"] = usuario
    if cor:
        cor_int = ler_cor(cor)
        if cor_int is None:
            await interaction.response.send_message(embed=embed_erro(MSG_COR_INVALIDA), ephemeral=True)
            return
        c["cor"] = cor_int
    if bio:
        c["bio"] = bio
    if foto is not None:
        if not foto_eh_imagem(foto):
            await interaction.response.send_message(embed=embed_erro("A foto precisa ser uma imagem (PNG, JPG, GIF ou WebP)."), ephemeral=True)
            return
        c["foto"] = foto.url
    elif remover_foto:
        c["foto"] = ""
    salvar(dados)
    await interaction.response.send_message(embed=embed_ok("Conta atualizada!", "Suas mudanças já valem para os próximos posts."), ephemeral=True)
    await interaction.followup.send(embed=embed_conta(c, interaction.user), ephemeral=True)


@tree.command(name="excluir-conta", description="Apaga a sua conta do SixDegrees, com confirmação antes")
@app_commands.guild_only()
async def excluir_conta(interaction: discord.Interaction):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message(embed=embed_erro("Você ainda não tem conta."), ephemeral=True)
        return
    await interaction.response.send_message(embed=embed_msg("Excluir sua conta?", "Tem certeza? Isso apaga sua conta do SixDegrees. Seus posts antigos continuam no canal."), view=ConfirmExcluirView(), ephemeral=True)


@tree.command(name="post", description="Publica um post no SixDegrees, com imagem e menção opcionais")
@app_commands.guild_only()
@app_commands.describe(imagem="Imagem opcional (vai no último embed)", mencionar_pessoa="Opcional: marca uma pessoa no post (Menciona: @)", mencionar_cargo="Opcional: marca um cargo/partido no post (Menciona: @)")
async def post(interaction: discord.Interaction, imagem: Optional[discord.Attachment] = None, mencionar_pessoa: Optional[discord.Member] = None, mencionar_cargo: Optional[discord.Role] = None):
    if pegar_conta(carregar(), interaction.guild_id, interaction.user.id) is None:
        await interaction.response.send_message(embed=embed_erro("Você precisa criar sua conta primeiro com /criar-conta."), ephemeral=True)
        return
    await interaction.response.send_modal(PostModal(imagem, mencionar_pessoa, mencionar_cargo))


@bot.event
async def on_ready():
    tentar_restaurar()
    try:
        bot.add_view(GenericPostView())
    except Exception:
        pass
    try:
        bot.add_view(GenericResponderView())
    except Exception:
        pass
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
