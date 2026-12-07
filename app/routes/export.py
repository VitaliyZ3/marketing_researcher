import json
import re
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlmodel import Session

from app.config import get_settings
from app.db import get_session
from app.models import Project, User
from app.pipeline.base import latest_output, latest_usable_run
from app.routes import current_user, get_project_or_404
from app.routes.creatives import creatives_with_context

router = APIRouter(dependencies=[Depends(current_user)])

RELEVANCE = {"high": "висока", "med": "середня", "low": "низька"}
TREND_STATUS = {"confirmed": "підтверджено", "hypothesis": "гіпотеза"}


def _cell(value) -> str:
    """Значення для клітинки Markdown-таблиці."""
    return str(value or "").replace("|", "\\|").replace("\n", " ")


def _list(items) -> str:
    return ", ".join(items) if items else "—"


def _stale_note(session: Session, project_id: int, step: str) -> list[str]:
    run = latest_usable_run(session, project_id, step)
    return ["> ⚠️ Результат застарів: попередні кроки було змінено після його генерації.", ""] if run and run.status == "stale" else []


def build_markdown(session: Session, project: Project) -> str:
    md: list[str] = [f"# {project.name}", "", f"_Звіт MarketingResearcher, {date.today().isoformat()}_", ""]

    brief = json.loads(project.brief_json) if project.brief_json else None
    md += ["## Бриф", ""]
    if brief:
        md += [
            f"- **Продукт / послуга:** {brief.get('product') or '—'}",
            f"- **Ніша:** {brief.get('niche') or '—'}",
            f"- **Гео:** {brief.get('geo') or '—'}",
            f"- **Мова контенту:** {brief.get('content_language') or '—'}",
            f"- **УТП:** {brief.get('usp') or '—'}",
            f"- **Конкуренти:** {_list(brief.get('competitors'))}",
            f"- **Канали:** {_list(brief.get('channels'))}",
            f"- **Гіпотези про ЦА:** {_list(brief.get('audience_hypotheses'))}",
            f"- **Цілі:** {_list(brief.get('goals'))}",
            f"- **Бюджет:** {brief.get('budget') or '—'}",
            f"- **Кольори бренду:** {_list(brief.get('brand_colors'))}",
            f"- **Візуальний стиль:** {brief.get('visual_style') or '—'}",
            "",
        ]
    else:
        md += ["_Бриф ще не підтверджено._", ""]

    trends = latest_output(session, project.id, "trends")
    md += ["## Тренди домену", ""]
    if trends:
        md += _stale_note(session, project.id, "trends")
        if trends.get("summary"):
            md += [trends["summary"], ""]
        for i, t in enumerate(trends["trends"], 1):
            md += [
                f"### {i}. {t['name']}",
                "",
                t["description"],
                "",
                f"- **Доказ:** {t['evidence']}",
                f"- **Джерело:** [{t['source_url']}]({t['source_url']}) ({t['source_date']})",
                f"- **Релевантність:** {RELEVANCE.get(t['relevance'], t['relevance'])} · "
                f"**Статус:** {TREND_STATUS.get(t['status'], t['status'])}",
                "",
            ]
    else:
        md += ["_Крок не виконано._", ""]

    audience = latest_output(session, project.id, "audience")
    md += ["## Цільова аудиторія", ""]
    if audience:
        md += _stale_note(session, project.id, "audience")
        md += ["### Сегменти", "", "| Сегмент | Пріоритет | Демографія | Географія | Психографія | Поведінка |", "|---|---|---|---|---|---|"]
        for s in audience["segments"]:
            md.append(
                f"| {_cell(s['name'])} | {RELEVANCE.get(s['priority'], s['priority'])} | {_cell(s['demographics'])} | "
                f"{_cell(s['geography'])} | {_cell(s['psychographics'])} | {_cell(s['behavior'])} |"
            )
        md += ["", "### Персони", ""]
        for p in audience["personas"]:
            j = p["jtbd"]
            md += [
                f"#### {p['name']}" + (f" ({p['segment']})" if p.get("segment") else ""),
                "",
                p["description"],
                "",
                f"- **Болі:** {_list(p['pains'])}",
                f"- **Мотивації:** {_list(p['motivations'])}",
                f"- **Заперечення:** {_list(p['objections'])}",
                f"- **JTBD:** {j['job']} · _тригер:_ {j['trigger']} · _бар'єр:_ {j['barrier']}",
                f"- **Канали:** {_list(p['channels'])}",
                f"- **Формати контенту:** {_list(p['content_formats'])}",
                "",
            ]
        if audience.get("audience_trends"):
            md += ["### Тренди ЦА", ""]
            for t in audience["audience_trends"]:
                md.append(f"- **{t['name']}** — {t['description']} ([джерело]({t['source_url']}){', ' + t['source_date'] if t.get('source_date') else ''})")
            md.append("")
    else:
        md += ["_Крок не виконано._", ""]

    strategy = latest_output(session, project.id, "strategy")
    md += ["## Маркетингова стратегія", ""]
    if strategy:
        md += _stale_note(session, project.id, "strategy")
        md += [f"**Позиціонування:** {strategy['positioning']}", "", "### Ключові меседжі", ""]
        for km in strategy["key_messages"]:
            md.append(f"- **{km['persona']}:** " + "; ".join(km["messages"]))
        md += ["", "### Канали", ""]
        md += [f"- **{c['name']}** — {c['rationale']}" for c in strategy["channels"]]
        md += ["", "### Контент-рубрики", ""]
        md += [f"- **{r['name']}** — {r['description']}" for r in strategy["rubrics"]]
        md += ["", "### Тон голосу", "", strategy["tone_of_voice"], "", "### KPI", "", "| Метрика | Ціль |", "|---|---|"]
        md += [f"| {_cell(k['metric'])} | {_cell(k['target'])} |" for k in strategy["kpis"]]
        md.append("")
    else:
        md += ["_Крок не виконано._", ""]

    plan = latest_output(session, project.id, "content_plan")
    md += ["## Контент-план (14 днів)", ""]
    if plan:
        md += _stale_note(session, project.id, "content_plan")
        md += [
            "| День | Дата | Канал | Рубрика | Формат | Персона | Тема | Гачок | Текст / тези | CTA | Креатив |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for i in sorted(plan["items"], key=lambda x: (x["day"], x["ref"])):
            md.append(
                f"| {i['day']} | {_cell(i.get('date'))} | {_cell(i['channel'])} | {_cell(i['rubric'])} | {_cell(i['format'])} | "
                f"{_cell(i['persona'])} | {_cell(i['topic'])} | {_cell(i['hook'])} | {_cell(i['text'])} | {_cell(i['cta'])} | "
                f"{'так' if i['needs_creative'] else '—'} |"
            )
        md.append("")
    else:
        md += ["_Крок не виконано._", ""]

    items, _ = creatives_with_context(session, project.id)
    md += ["## Промпти креативів", ""]
    if items:
        md += _stale_note(session, project.id, "creatives")
        for it in items:
            c, p, meta = it["creative"], it["plan_item"], it["meta"]
            title = f"{c.plan_item_ref} · {c.format}"
            if p:
                title += f" · {p['channel']} / {p['format']} — {p['topic']}"
            md += [f"### {title}", ""]
            if meta.get("on_image_text"):
                md += [f"Текст на зображенні: «{meta['on_image_text']}»", ""]
            md += ["```text", c.prompt, "```", ""]
            if c.image_status == "done" and c.image_path:
                md += [f"Зображення: `{(get_settings().data_dir / c.image_path).as_posix()}`", ""]
    else:
        md += ["_Крок не виконано._", ""]

    return "\n".join(md)


def _slug(name: str) -> str:
    return re.sub(r"[^\w-]+", "-", name, flags=re.UNICODE).strip("-")[:60] or "project"


@router.get("/projects/{project_id}/export.md")
def export_markdown(project_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)):
    project = get_project_or_404(session, project_id, user)
    content = build_markdown(session, project)
    filename = f"{project.id}-{_slug(project.name)}.md"
    exports = get_settings().exports_dir
    exports.mkdir(parents=True, exist_ok=True)
    (exports / filename).write_text(content, encoding="utf-8")
    ascii_name = f"project-{project.id}.md"
    return Response(
        content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"},
    )
