"""Serveur MCP atomique du Dashupeur.

Chaque outil fait une seule chose. Sa sortie est conçue pour être consommée
par un autre outil. Le LLM joue le rôle du shell et compose les appels.

Philosophie Unix appliquée aux outils MCP :
- Une responsabilité unique
- Interface minimale
- Composition plutôt que paramètres multiples

Partage la même base SQLite que le projet original (via DASHUPEUR_DB ou
le fichier dashupeur.db à côté).
"""
from datetime import datetime, timedelta, timezone
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from db import (
    add_x_pick, get_all_news, get_conn, get_news, get_x_picks, init_db,
    remove_x_pick, set_x_tweet, update_status,
)
from engine import export_hebdo, fetch_all_feeds, parse_published
from xposts import TWEET_MAX, build_tweet, tweet_length

STATUS_LABELS = {
    "major": "🔥 gros sujet",
    "vrac": "⚡ épluchure",
    "inbox": "📥 à trier",
    "ignored": "🗑️ ignorée",
}

mcp = MCPServer(
    name="le-dashupeur-atomic",
    title="Le Dashupeur (outils atomiques)",
    instructions=(
        "Le Dashupeur est la régie d'actualité gaming d'une chaîne YouTube française "
        "(émission hebdomadaire « On épluche l'actu »). Les outils sont atomiques : "
        "compose-les. Commence souvent par lister_ids, puis filtre, puis lis les détails, "
        "puis classe. Réponds en français."
    ),
)
init_db()

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def _brief(item: dict, summary_chars: int = 220) -> dict:
    dt = parse_published(item.get("published"))
    summary = (item.get("summary") or "").strip()
    return {
        "id": item["id"],
        "titre": item["title"],
        "source": item["source"],
        "score": item["score"],
        "date": dt.astimezone().strftime("%d/%m %H:%M") if dt else "inconnue",
        "statut": item.get("status", ""),
        "resume": summary[:summary_chars] + ("…" if len(summary) > summary_chars else ""),
    }


def _existing_ids(news_ids: list[str]) -> tuple[list[str], list[str]]:
    if not news_ids:
        return [], []
    with get_conn() as conn:
        found = {r[0] for r in conn.execute(
            f"SELECT id FROM news WHERE id IN ({','.join('?' * len(news_ids))})", news_ids)}
    return [i for i in news_ids if i in found], [i for i in news_ids if i not in found]


# ---------------------------------------------------------------------------
# Production de listes
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def lister_ids(limite: int = 500) -> list[str]:
    """Renvoie une liste plate d'identifiants de news, des plus récentes aux plus anciennes.

    Point de départ de toute composition. Les autres outils de filtre prennent
    cette liste en entrée.
    """
    items = get_all_news(limit=limite)
    return [n["id"] for n in items]


@mcp.tool(annotations=READ_ONLY)
def etat_hebdo() -> dict:
    """Snapshot de l'état actuel : gros sujets, épluchures et sélection Espace X."""
    picks = get_x_picks()
    return {
        "gros_sujets": [_brief(n, 0) for n in get_news(status="major")],
        "epluchures": [_brief(n, 0) for n in get_news(status="vrac")],
        "espace_x": [_brief(n, 0) | {"tweet": n.get("x_tweet") or "(texte automatique)"} for n in picks],
        "a_trier": len(get_news(status="inbox")),
    }


# ---------------------------------------------------------------------------
# Filtres (prennent une liste d'ids, renvoient une sous-liste)
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def filtrer_par_statut(
    news_ids: list[str],
    statut: Literal["inbox", "major", "vrac", "ignored"],
) -> list[str]:
    """Garde uniquement les news qui ont le statut demandé."""
    if not news_ids:
        return []
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id FROM news WHERE id IN ({','.join('?' * len(news_ids))}) AND status = ?",
            news_ids + [statut],
        ).fetchall()
    kept = {r[0] for r in rows}
    return [i for i in news_ids if i in kept]


@mcp.tool(annotations=READ_ONLY)
def filtrer_recents(news_ids: list[str], jours: int = 7) -> list[str]:
    """Garde uniquement les news publiées dans les N derniers jours."""
    if not news_ids or jours <= 0:
        return news_ids
    since = datetime.now(timezone.utc) - timedelta(days=jours)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, published FROM news WHERE id IN ({','.join('?' * len(news_ids))})",
            news_ids,
        ).fetchall()
    kept = set()
    for row in rows:
        dt = parse_published(row["published"])
        if dt and dt >= since:
            kept.add(row["id"])
    return [i for i in news_ids if i in kept]


@mcp.tool(annotations=READ_ONLY)
def filtrer_score(news_ids: list[str], score_min: int = 0) -> list[str]:
    """Garde uniquement les news dont le score de pertinence est ≥ seuil."""
    if not news_ids:
        return []
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id FROM news WHERE id IN ({','.join('?' * len(news_ids))}) AND score >= ?",
            news_ids + [score_min],
        ).fetchall()
    kept = {r[0] for r in rows}
    return [i for i in news_ids if i in kept]


@mcp.tool(annotations=READ_ONLY)
def rechercher(news_ids: list[str], texte: str) -> list[str]:
    """Garde les news dont le titre, le résumé ou la source contient le texte (insensible à la casse)."""
    if not news_ids or not texte.strip():
        return news_ids
    needle = texte.lower()
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, title, summary, source FROM news WHERE id IN ({','.join('?' * len(news_ids))})",
            news_ids,
        ).fetchall()
    kept = set()
    for row in rows:
        blob = f"{row['title']} {row['summary'] or ''} {row['source']}".lower()
        if needle in blob:
            kept.add(row["id"])
    return [i for i in news_ids if i in kept]


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------

@mcp.tool(annotations=READ_ONLY)
def lire_news(news_id: str) -> dict:
    """Détail complet d'une news (titre, lien, source, date, score, mots-clés, statut, résumé)."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM news WHERE id = ?", (news_id,)).fetchone()
    if not row:
        raise ToolError(f"Aucune news avec l'id {news_id}.")
    item = dict(row)
    return _brief(item, summary_chars=2000) | {"lien": item["url"], "mots_cles": item["tags"]}


@mcp.tool(annotations=READ_ONLY)
def lire_plusieurs(news_ids: list[str], resume_chars: int = 220) -> list[dict]:
    """Version compacte de plusieurs news (pratique après un filtrage)."""
    if not news_ids:
        return []
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM news WHERE id IN ({','.join('?' * len(news_ids))})",
            news_ids,
        ).fetchall()
    by_id = {r["id"]: dict(r) for r in rows}
    return [_brief(by_id[i], resume_chars) for i in news_ids if i in by_id]


# ---------------------------------------------------------------------------
# Actions (effets de bord)
# ---------------------------------------------------------------------------

@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, openWorldHint=True, idempotentHint=True))
def scanner_actualite() -> str:
    """Récupère les dernières news de tous les flux RSS et les ajoute à la base.
    Les doublons sont ignorés. À lancer avant de composer une sélection si le dernier scan est ancien.
    """
    added, errors = fetch_all_feeds()
    message = f"Scan terminé : {added} nouvelle(s) news."
    if errors:
        message += f" {len(errors)} flux en erreur : " + " ; ".join(errors[:5])
    return message


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def classer_news(news_ids: list[str], statut: Literal["major", "vrac", "inbox", "ignored"]) -> str:
    """Change le statut de news (major = gros sujet, vrac = épluchure, inbox = à trier, ignored = écarter).
    Rien n'est supprimé.
    """
    ok, missing = _existing_ids(news_ids)
    for news_id in ok:
        update_status(news_id, statut)
    message = f"{len(ok)} news classée(s) en {STATUS_LABELS[statut]}."
    if missing:
        message += f" Id inconnus ignorés : {', '.join(missing)}."
    return message


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def gerer_espace_x(news_ids: list[str], action: Literal["ajouter", "retirer"] = "ajouter") -> str:
    """Ajoute des news à la sélection de l'Espace X, ou les en retire. Indépendant de l'émission."""
    ok, missing = _existing_ids(news_ids)
    for news_id in ok:
        (add_x_pick if action == "ajouter" else remove_x_pick)(news_id)
    verb = "ajoutée(s) à" if action == "ajouter" else "retirée(s) de"
    message = f"{len(ok)} news {verb} l'Espace X."
    if missing:
        message += f" Id inconnus ignorés : {', '.join(missing)}."
    return message


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
def rediger_tweet(news_id: str, texte: str) -> dict:
    """Enregistre le tweet d'une news dans l'Espace X (la news y est ajoutée si besoin).

    Écris le tweet en français, SANS le lien : l'app ajoute « 🔗 lien » à la fin.
    Un texte trop long est signalé (trop_long=true). Texte vide = revenir au texte automatique.
    """
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM news WHERE id = ?", (news_id,)).fetchone()
    if not row:
        raise ToolError(f"Aucune news avec l'id {news_id}.")
    item = dict(row)
    texte = texte.strip()
    add_x_pick(news_id)
    set_x_tweet(news_id, texte or None)
    with_link = f"{texte}\n\n🔗 {item['url']}" if texte else build_tweet(item)
    length = tweet_length(with_link)
    return {
        "tweet_final": with_link if length <= TWEET_MAX else build_tweet(item, body=texte or None),
        "longueur": length,
        "trop_long": length > TWEET_MAX,
    }


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False))
def generer_pack_hebdo() -> str:
    """Génère le pack de l'épisode (script + description YouTube) à partir des gros sujets et épluchures actuels.
    Les trailers ne sont pas téléchargés ici.
    """
    majors, vracs = get_news(status="major"), get_news(status="vrac")
    if not majors and not vracs:
        raise ToolError("L'épisode est vide : classe d'abord des news en major ou vrac.")
    out = export_hebdo(majors, vracs, download_videos=False, ai_cfg=None)
    return f"Pack généré dans {out} ({len(majors)} gros sujets, {len(vracs)} épluchures)."


# ---------------------------------------------------------------------------
# Prompts (séquences de composition)
# ---------------------------------------------------------------------------

@mcp.prompt(title="Préparer On épluche l'actu (atomique)")
def preparer_hebdo(gros_sujets: int = 10, en_vrac: int = 8) -> str:
    """Consigne qui force la composition d'outils atomiques."""
    return (
        "Prépare l'épisode de cette semaine d'« On épluche l'actu » en composant les outils atomiques :\n"
        "1. Regarde l'état actuel avec etat_hebdo.\n"
        "2. Si besoin, lance scanner_actualite.\n"
        "3. Obtiens une liste d'ids avec lister_ids.\n"
        "4. Filtre : filtrer_par_statut(..., \"inbox\") puis filtrer_recents(..., 7) puis éventuellement filtrer_score.\n"
        "5. Lis les détails des plus prometteurs avec lire_plusieurs.\n"
        f"6. Choisis {gros_sujets} GROS SUJETS et {en_vrac} ÉPLUCHURES (varie les jeux, évite les doublons d'histoire).\n"
        "7. Montre-moi ta sélection avec les raisons, et attends mon accord.\n"
        "8. Après mon accord, applique avec classer_news (d'abord major, puis vrac)."
    )


@mcp.prompt(title="Tweets de la semaine (atomique)")
def tweets_de_la_semaine(nombre: int = 5) -> str:
    """Consigne pour rédiger des tweets en composant les outils."""
    return (
        f"Choisis les {nombre} news les plus marquantes des 2 derniers jours en composant les outils :\n"
        "1. lister_ids → filtrer_recents(..., 2) → lire_plusieurs.\n"
        "2. Rédige pour chacune un tweet en français (style Dashup, sans lien, sans hashtag).\n"
        "3. Montre-les-moi d'abord.\n"
        "4. Après mon accord, enregistre-les avec rediger_tweet et vérifie que trop_long est false."
    )


if __name__ == "__main__":
    mcp.run("stdio")
