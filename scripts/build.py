#!/usr/bin/env python3
"""从 content/*.json 与 templates/*.css 构建完全自包含的静态 HTML 页面（docs/*.html）。

仅依赖 Python 3.9+ 标准库，无需安装第三方包。

用法：
  python3 scripts/build.py                          # 校验内容并生成 docs/index.html 与 docs/stage-01..05.html
  python3 scripts/build.py --out-dir _site --nojekyll  # 构建到指定目录（用于 GitHub Pages Actions 发布）
  python3 scripts/build.py --check                  # 校验内容并检查目标目录 HTML 是否与源码同步（不写入）
  python3 scripts/build.py --validate-only          # 仅校验 content/*.json，不生成 HTML
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONTENT_DIR = ROOT_DIR / "content"
TEMPLATES_DIR = ROOT_DIR / "templates"
DOCS_DIR = ROOT_DIR / "docs"

VALID_PLACE_TYPES = ("client", "ours", "cloud")
VALID_BRANCH_TONES = ("green", "orange", "red", "blue")

CHEVRON_SVG = (
    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2.2" stroke-linecap="round" '
    'stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>'
)

CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
BOLD_SPAN_RE = re.compile(r"\*\*([^*\n]+?)\*\*")
ACCENT_SPAN_RE = re.compile(r"==([^=\n]+?)==")
RAW_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9-]*(?:\s[^>]*)?>")


def esc_text(text: str) -> str:
    return html.escape(text, quote=False)


def esc_attr(text: str) -> str:
    return html.escape(text, quote=True)


def indent_block(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join((prefix + line) if line else "" for line in text.splitlines())


def render_inline(text: str, *, allow_accent: bool = False) -> str:
    """将轻量行内标记转换为安全 HTML（先转义，再渲染 `code` / **bold** / ==accent==）。"""
    escaped = esc_text(text)

    # 先保护行内代码，避免代码内的 ** 或 == 被误解析
    code_tokens: list[str] = []

    def _stash_code(match: re.Match[str]) -> str:
        idx = len(code_tokens)
        code_tokens.append(f"<code>{match.group(1)}</code>")
        return f"\x00CODE{idx}\x00"

    rendered = CODE_SPAN_RE.sub(_stash_code, escaped)
    rendered = BOLD_SPAN_RE.sub(r"<strong>\1</strong>", rendered)
    if allow_accent:
        rendered = ACCENT_SPAN_RE.sub(r'<span class="hero-accent">\1</span>', rendered)

    for idx, snippet in enumerate(code_tokens):
        rendered = rendered.replace(f"\x00CODE{idx}\x00", snippet)
    return rendered


def check_inline_syntax(text: str, loc: str, errors: list[str], *, allow_accent: bool = False) -> None:
    if RAW_HTML_TAG_RE.search(text):
        errors.append(f"{loc}: 检测到原始 HTML 标签，请改用 **加粗** / `代码` / ==高亮== 语法")

    # 去掉合法的 `code` 后检查残留反引号
    stripped_code = CODE_SPAN_RE.sub("", text)
    if "`" in stripped_code:
        errors.append(f"{loc}: 存在未闭合或非法的反引号 `")

    stripped_bold = BOLD_SPAN_RE.sub("", stripped_code)
    if "**" in stripped_bold:
        errors.append(f"{loc}: 存在未闭合的加粗标记 **")

    if allow_accent:
        stripped_accent = ACCENT_SPAN_RE.sub("", stripped_bold)
        if "==" in stripped_accent:
            errors.append(f"{loc}: 存在未闭合的高亮标记 ==")
    elif "==" in stripped_bold:
        errors.append(f"{loc}: 当前字段不支持 ==高亮== 标记（仅标题字段支持）")


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise SystemExit(f"[错误] 找不到文件：{path}") from exc
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[错误] JSON 语法错误：{path} 第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"[错误] {path} 顶层必须是 JSON 对象")
    return data


def require_non_empty_str(obj: dict[str, Any], key: str, loc: str, errors: list[str], *, allow_accent: bool = False, check_inline: bool = True) -> str:
    val = obj.get(key)
    if not isinstance(val, str) or not val.strip():
        errors.append(f"{loc}.{key}: 必须为非空字符串")
        return ""
    if check_inline:
        check_inline_syntax(val, f"{loc}.{key}", errors, allow_accent=allow_accent)
    return val


def require_str_list(obj: dict[str, Any], key: str, loc: str, errors: list[str], *, min_items: int = 1) -> list[str]:
    val = obj.get(key)
    if not isinstance(val, list) or len(val) < min_items:
        errors.append(f"{loc}.{key}: 必须为至少包含 {min_items} 项的数组")
        return []
    result: list[str] = []
    for i, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{loc}.{key}[{i}]: 必须为非空字符串")
        else:
            check_inline_syntax(item, f"{loc}.{key}[{i}]", errors)
            result.append(item)
    return result


def validate_site(site: dict[str, Any], errors: list[str]) -> None:
    loc = "content/site.json"
    brand = site.get("brand")
    if not isinstance(brand, dict):
        errors.append(f"{loc}.brand: 必须为对象")
    else:
        for k in ("mark", "title", "subtitle", "print_label", "overview_nav_label"):
            val = brand.get(k)
            if not isinstance(val, str) or (k != "subtitle" and not val.strip()):
                errors.append(f"{loc}.brand.{k}: 必须为字符串")

    roles = site.get("roles")
    if not isinstance(roles, dict) or not roles:
        errors.append(f"{loc}.roles: 必须为非空角色字典")
    else:
        for rid, rinfo in roles.items():
            if not isinstance(rinfo, dict):
                errors.append(f"{loc}.roles.{rid}: 必须为对象")
                continue
            require_non_empty_str(rinfo, "name", f"{loc}.roles.{rid}", errors)
            require_non_empty_str(rinfo, "short_name", f"{loc}.roles.{rid}", errors)

    stages = site.get("stages")
    if not isinstance(stages, list) or not stages:
        errors.append(f"{loc}.stages: 必须为非空阶段 slug 列表")
    elif len(set(stages)) != len(stages):
        errors.append(f"{loc}.stages: 存在重复的阶段 slug")

    ov = site.get("overview_page")
    if not isinstance(ov, dict):
        errors.append(f"{loc}.overview_page: 必须为对象")
        return
    require_non_empty_str(ov, "page_title", f"{loc}.overview_page", errors)
    require_non_empty_str(ov, "filter_label", f"{loc}.overview_page", errors)
    require_non_empty_str(ov, "footer", f"{loc}.overview_page", errors)

    hero = ov.get("hero")
    if not isinstance(hero, dict):
        errors.append(f"{loc}.overview_page.hero: 必须为对象")
    else:
        require_non_empty_str(hero, "tag", f"{loc}.overview_page.hero", errors)
        require_non_empty_str(hero, "version", f"{loc}.overview_page.hero", errors)
        require_non_empty_str(hero, "title", f"{loc}.overview_page.hero", errors, allow_accent=True)
        require_non_empty_str(hero, "lead", f"{loc}.overview_page.hero", errors)
        if "extra_meta_chips" in hero:
            require_str_list(hero, "extra_meta_chips", f"{loc}.overview_page.hero", errors, min_items=0)

    principles = ov.get("principles")
    if not isinstance(principles, dict):
        errors.append(f"{loc}.overview_page.principles: 必须为对象")
    else:
        require_non_empty_str(principles, "title", f"{loc}.overview_page.principles", errors)
        require_str_list(principles, "items", f"{loc}.overview_page.principles", errors, min_items=1)

    lifecycle = ov.get("lifecycle")
    if not isinstance(lifecycle, dict):
        errors.append(f"{loc}.overview_page.lifecycle: 必须为对象")
    else:
        require_non_empty_str(lifecycle, "title", f"{loc}.overview_page.lifecycle", errors)
        require_non_empty_str(lifecycle, "desc", f"{loc}.overview_page.lifecycle", errors)
        require_non_empty_str(lifecycle, "status_template", f"{loc}.overview_page.lifecycle", errors)


def validate_stage(
    slug: str,
    stage: dict[str, Any],
    valid_roles: set[str],
    seen_step_ids: set[str],
    errors: list[str],
) -> None:
    loc = f"content/{slug}.json"
    sid = require_non_empty_str(stage, "id", loc, errors)
    sslug = require_non_empty_str(stage, "slug", loc, errors)
    if sslug and sslug != slug:
        errors.append(f"{loc}.slug: 值 '{sslug}' 与文件名 '{slug}' 不一致")
    if sid and sslug and sslug != f"stage-{sid}":
        errors.append(f"{loc}.id: 阶段编号 '{sid}' 与 slug '{sslug}' 不匹配")

    for k in ("name", "nav_label", "page_title", "footer"):
        require_non_empty_str(stage, k, loc, errors)

    ov = stage.get("overview")
    if not isinstance(ov, dict):
        errors.append(f"{loc}.overview: 必须为对象")
    else:
        for k in (
            "quick_desc",
            "quick_cta",
            "owner_summary",
            "detail_title",
            "detail_desc",
            "enter_label",
            "deliverables_summary",
            "exit_gate_summary",
        ):
            require_non_empty_str(ov, k, f"{loc}.overview", errors)
        if not isinstance(ov.get("csc_aligned"), bool):
            errors.append(f"{loc}.overview.csc_aligned: 必须为布尔值 true/false")

    hero = stage.get("hero")
    if not isinstance(hero, dict):
        errors.append(f"{loc}.hero: 必须为对象")
    else:
        require_non_empty_str(hero, "tag", f"{loc}.hero", errors)
        require_non_empty_str(hero, "version", f"{loc}.hero", errors)
        require_non_empty_str(hero, "title", f"{loc}.hero", errors, allow_accent=True)
        require_non_empty_str(hero, "lead", f"{loc}.hero", errors)
        require_str_list(hero, "meta_chips", f"{loc}.hero", errors, min_items=1)

    bp = stage.get("blueprint")
    if not isinstance(bp, dict):
        errors.append(f"{loc}.blueprint: 必须为对象")
    else:
        require_non_empty_str(bp, "title", f"{loc}.blueprint", errors)
        require_non_empty_str(bp, "desc", f"{loc}.blueprint", errors)
        require_non_empty_str(bp, "grid_columns", f"{loc}.blueprint", errors, check_inline=False)
        tc = bp.get("tablet_columns", 1)
        if not isinstance(tc, int) or tc < 1 or tc > 4:
            errors.append(f"{loc}.blueprint.tablet_columns: 必须为 1～4 的整数")
        legend = bp.get("legend")
        if not isinstance(legend, list) or not legend:
            errors.append(f"{loc}.blueprint.legend: 必须为非空数组")
        else:
            for i, item in enumerate(legend):
                if not isinstance(item, dict):
                    errors.append(f"{loc}.blueprint.legend[{i}]: 必须为对象")
                    continue
                if item.get("type") not in VALID_PLACE_TYPES:
                    errors.append(f"{loc}.blueprint.legend[{i}].type: 必须属于 {VALID_PLACE_TYPES}")
                require_non_empty_str(item, "label", f"{loc}.blueprint.legend[{i}]", errors)

    filter_roles = stage.get("filter_roles")
    filter_role_set: set[str] = set()
    if not isinstance(filter_roles, list) or not filter_roles:
        errors.append(f"{loc}.filter_roles: 必须为非空角色 ID 数组")
    else:
        for i, rid in enumerate(filter_roles):
            if rid not in valid_roles:
                errors.append(f"{loc}.filter_roles[{i}]: 未知角色 ID '{rid}'")
            elif rid in filter_role_set:
                errors.append(f"{loc}.filter_roles[{i}]: 角色 ID '{rid}' 重复")
            else:
                filter_role_set.add(rid)

    groups = stage.get("groups")
    group_ids: set[str] = set()
    if not isinstance(groups, list) or not groups:
        errors.append(f"{loc}.groups: 必须为非空分组数组")
    else:
        for i, grp in enumerate(groups):
            gloc = f"{loc}.groups[{i}]"
            if not isinstance(grp, dict):
                errors.append(f"{gloc}: 必须为对象")
                continue
            gid = require_non_empty_str(grp, "id", gloc, errors)
            if gid in group_ids:
                errors.append(f"{gloc}.id: 分组编号 '{gid}' 重复")
            elif gid:
                group_ids.add(gid)
            require_non_empty_str(grp, "title", gloc, errors)
            require_non_empty_str(grp, "desc", gloc, errors)
            if "badge" in grp:
                require_non_empty_str(grp, "badge", gloc, errors)
            if "phase_badge" in grp:
                require_non_empty_str(grp, "phase_badge", gloc, errors)

    steps = stage.get("steps")
    group_step_counts: dict[str, int] = {gid: 0 for gid in group_ids}
    used_roles: set[str] = set()
    if not isinstance(steps, list) or not steps:
        errors.append(f"{loc}.steps: 必须为非空步骤数组")
    else:
        for i, step in enumerate(steps):
            sloc = f"{loc}.steps[{i}]"
            if not isinstance(step, dict):
                errors.append(f"{sloc}: 必须为对象")
                continue
            step_id = require_non_empty_str(step, "id", sloc, errors)
            step_no = require_non_empty_str(step, "no", sloc, errors)
            if step_id:
                sloc = f"{loc}#{step_id}"
                if step_id in seen_step_ids:
                    errors.append(f"{sloc}: 步骤 ID '{step_id}' 全局重复")
                seen_step_ids.add(step_id)
                if step_no and step_id != f"step-{step_no}":
                    errors.append(f"{sloc}: id '{step_id}' 与编号 no '{step_no}' 不一致")

            grp_ref = require_non_empty_str(step, "group", sloc, errors)
            if grp_ref not in group_ids:
                errors.append(f"{sloc}.group: 未知分组 '{grp_ref}'（可用分组：{sorted(group_ids)}）")
            else:
                group_step_counts[grp_ref] += 1

            for k in ("title", "desc", "output_tag", "flow_title", "branch_title"):
                require_non_empty_str(step, k, sloc, errors)
            for opt_k in ("route_title", "route_sub", "customer_role"):
                if opt_k in step:
                    require_non_empty_str(step, opt_k, sloc, errors)

            if "default_open" in step and not isinstance(step["default_open"], bool):
                errors.append(f"{sloc}.default_open: 必须为布尔值")

            lead = step.get("lead")
            if lead not in valid_roles:
                errors.append(f"{sloc}.lead: 未知角色 ID '{lead}'")
            else:
                used_roles.add(lead)

            collab = step.get("collab")
            if not isinstance(collab, list):
                errors.append(f"{sloc}.collab: 必须为数组")
            else:
                seen_collab: set[str] = set()
                for rid in collab:
                    if rid not in valid_roles:
                        errors.append(f"{sloc}.collab: 未知角色 ID '{rid}'")
                    elif rid == lead:
                        errors.append(f"{sloc}.collab: 角色 '{rid}' 已是主责，不应重复出现在协作列表")
                    elif rid in seen_collab:
                        errors.append(f"{sloc}.collab: 角色 '{rid}' 重复")
                    else:
                        seen_collab.add(rid)
                        used_roles.add(rid)

            if "extra_roles" in step:
                eroles = step["extra_roles"]
                if not isinstance(eroles, list):
                    errors.append(f"{sloc}.extra_roles: 必须为数组")
                else:
                    for j, er in enumerate(eroles):
                        if not isinstance(er, dict):
                            errors.append(f"{sloc}.extra_roles[{j}]: 必须为对象")
                            continue
                        require_non_empty_str(er, "label", f"{sloc}.extra_roles[{j}]", errors)
                        require_non_empty_str(er, "value", f"{sloc}.extra_roles[{j}]", errors)

            place = step.get("place")
            if not isinstance(place, dict):
                errors.append(f"{sloc}.place: 必须为对象")
            else:
                if place.get("type") not in VALID_PLACE_TYPES:
                    errors.append(f"{sloc}.place.type: 必须属于 {VALID_PLACE_TYPES}")
                require_non_empty_str(place, "label", f"{sloc}.place", errors)

            if "route_place_type" in step and step["route_place_type"] not in VALID_PLACE_TYPES:
                errors.append(f"{sloc}.route_place_type: 必须属于 {VALID_PLACE_TYPES}")

            if "csc" in step:
                csc = step["csc"]
                if not isinstance(csc, dict):
                    errors.append(f"{sloc}.csc: 必须为对象")
                else:
                    require_non_empty_str(csc, "label", f"{sloc}.csc", errors)
                    pages = csc.get("pages")
                    if not isinstance(pages, list) or not pages:
                        errors.append(f"{sloc}.csc.pages: 必须为非空数组")
                    else:
                        for j, pg in enumerate(pages):
                            if not isinstance(pg, dict):
                                errors.append(f"{sloc}.csc.pages[{j}]: 必须为对象")
                                continue
                            require_non_empty_str(pg, "name", f"{sloc}.csc.pages[{j}]", errors)
                            require_non_empty_str(pg, "path", f"{sloc}.csc.pages[{j}]", errors)
                    if "gap_note" in csc:
                        require_non_empty_str(csc, "gap_note", f"{sloc}.csc", errors)

            require_str_list(step, "flows", sloc, errors, min_items=1)
            require_str_list(step, "inputs", sloc, errors, min_items=1)
            require_str_list(step, "outputs", sloc, errors, min_items=1)
            require_str_list(step, "dod", sloc, errors, min_items=1)
            require_str_list(step, "redlines", sloc, errors, min_items=1)

            branches = step.get("branches")
            if not isinstance(branches, list) or not branches:
                errors.append(f"{sloc}.branches: 必须为非空数组")
            else:
                for j, br in enumerate(branches):
                    bloc = f"{sloc}.branches[{j}]"
                    if not isinstance(br, dict):
                        errors.append(f"{bloc}: 必须为对象")
                        continue
                    if br.get("tone") not in VALID_BRANCH_TONES:
                        errors.append(f"{bloc}.tone: 必须属于 {VALID_BRANCH_TONES}")
                    require_non_empty_str(br, "title", bloc, errors)
                    require_non_empty_str(br, "detail", bloc, errors)

    for gid, cnt in group_step_counts.items():
        if cnt == 0:
            errors.append(f"{loc}.groups: 分组 '{gid}' 下没有任何步骤")

    missing_filters = sorted(used_roles - filter_role_set)
    if missing_filters:
        errors.append(f"{loc}.filter_roles: 步骤中使用了角色 {missing_filters}，但未加入 filter_roles")

    eg = stage.get("exit_gate")
    if not isinstance(eg, dict):
        errors.append(f"{loc}.exit_gate: 必须为对象")
    else:
        require_non_empty_str(eg, "title", f"{loc}.exit_gate", errors)
        require_non_empty_str(eg, "desc", f"{loc}.exit_gate", errors)
        require_str_list(eg, "items", f"{loc}.exit_gate", errors, min_items=1)
        nxt = eg.get("next")
        if not isinstance(nxt, dict):
            errors.append(f"{loc}.exit_gate.next: 必须为对象")
        else:
            for k in ("href", "kicker", "title", "desc"):
                require_non_empty_str(nxt, k, f"{loc}.exit_gate.next", errors)


def render_topnav(site: dict[str, Any], stages: list[dict[str, Any]], active_href: str) -> str:
    brand = site["brand"]
    nav_links = [
        (
            "index.html",
            brand["overview_nav_label"],
        )
    ] + [(f'{st["slug"]}.html', st["nav_label"]) for st in stages]

    link_lines = []
    for href, label in nav_links:
        cls = ' class="active"' if href == active_href else ""
        link_lines.append(f'      <a href="{esc_attr(href)}"{cls}>{esc_text(label)}</a>')

    return (
        '  <!-- Top Navigation -->\n'
        '  <header class="topnav">\n'
        '    <a class="brand" href="index.html">\n'
        f'      <div class="brand-mark">{esc_text(brand["mark"])}</div>\n'
        '      <div>\n'
        f'        <div class="brand-title">{esc_text(brand["title"])}</div>\n'
        f'        <div class="brand-sub">{esc_text(brand["subtitle"])}</div>\n'
        '      </div>\n'
        '    </a>\n'
        '    <nav class="menu">\n'
        + "\n".join(link_lines)
        + "\n    </nav>\n"
        f'    <button class="print-btn" onclick="window.print()">{esc_text(brand["print_label"])}</button>\n'
        '  </header>'
    )


def render_index_html(
    site: dict[str, Any],
    stages: list[dict[str, Any]],
    base_css: str,
    index_css: str,
) -> str:
    ov = site["overview_page"]
    hero = ov["hero"]
    roles = site["roles"]

    stage_count = len(stages)
    total_steps = sum(len(st["steps"]) for st in stages)
    role_count = len(roles)

    meta_chips = [
        f'<span class="meta-chip"><strong>{stage_count}</strong> 个核心阶段</span>',
        f'<span class="meta-chip"><strong>{total_steps}</strong> 个标准步骤</span>',
        f'<span class="meta-chip"><strong>{role_count}</strong> 类内部角色协同</span>',
    ]
    for chip in hero.get("extra_meta_chips", []):
        meta_chips.append(f'<span class="meta-chip">{render_inline(chip)}</span>')

    principle_items = "\n".join(
        f"          <li>{render_inline(item)}</li>" for item in ov["principles"]["items"]
    )

    quick_cards: list[str] = []
    for st in stages:
        st_ov = st["overview"]
        quick_cards.append(
            f'        <a class="stage-quick-card" href="{esc_attr(st["slug"])}.html">\n'
            '          <div class="stage-quick-top">\n'
            f'            <span class="stage-no-badge">{esc_text(st["id"])}</span>\n'
            f'            <span class="stage-step-count">{len(st["steps"])} 步</span>\n'
            '          </div>\n'
            f'          <h3>{esc_text(st["name"])}</h3>\n'
            f'          <p>{render_inline(st_ov["quick_desc"])}</p>\n'
            '          <div class="stage-quick-foot">\n'
            f'            <span>{esc_text(st_ov["quick_cta"])}</span>\n'
            '            <span class="stage-quick-arrow">→</span>\n'
            '          </div>\n'
            '        </a>'
        )

    role_buttons = ['        <button class="role-chip active" data-role="all">全部角色</button>']
    for rid, rinfo in roles.items():
        role_buttons.append(
            f'        <button class="role-chip" data-role="{esc_attr(rid)}">{esc_text(rinfo["name"])}</button>'
        )

    detail_cards: list[str] = []
    for st in stages:
        st_ov = st["overview"]
        csc_pill = '\n              <span class="csc-pill">CSC 实操对照</span>' if st_ov["csc_aligned"] else ""
        chip_lines: list[str] = []
        for step in st["steps"]:
            collab_attr = " ".join(step["collab"])
            owner_short = roles[step["lead"]]["short_name"]
            chip_lines.append(
                f'          <a class="step-chip" href="{esc_attr(st["slug"])}.html#{esc_attr(step["id"])}" '
                f'data-lead="{esc_attr(step["lead"])}" data-collab="{esc_attr(collab_attr)}">\n'
                f'            <div class="step-chip-left"><span class="step-chip-no">{esc_text(step["no"])}</span>'
                f'<span class="step-chip-name">{esc_text(step["title"])}</span></div>\n'
                f'            <span class="step-chip-owner">{esc_text(owner_short)}</span>\n'
                '          </a>'
            )

        detail_cards.append(
            f'      <!-- STAGE {esc_text(st["id"])} -->\n'
            f'      <article class="stage-detail-card" data-stage="{esc_attr(st["id"])}">\n'
            '        <div class="stage-detail-head">\n'
            '          <div class="stage-detail-title-wrap">\n'
            '            <div class="stage-detail-kicker">\n'
            f'              <span class="stage-code-pill">STAGE {esc_text(st["id"])} · {esc_text(st["name"])}</span>\n'
            f'              <span class="owner-pill">{esc_text(st_ov["owner_summary"])}</span>'
            f'{csc_pill}\n'
            f'              <span class="stage-role-badge" data-stage-badge="{esc_attr(st["id"])}"></span>\n'
            '            </div>\n'
            f'            <h3>{esc_text(st_ov["detail_title"])}</h3>\n'
            f'            <p>{render_inline(st_ov["detail_desc"])}</p>\n'
            '          </div>\n'
            f'          <a class="enter-btn" href="{esc_attr(st["slug"])}.html">{esc_text(st_ov["enter_label"])}</a>\n'
            '        </div>\n\n'
            '        <div class="step-chips-grid">\n'
            + "\n".join(chip_lines)
            + "\n        </div>\n\n"
            '        <div class="stage-meta-grid">\n'
            '          <div class="stage-meta-box">\n'
            '            <div class="stage-meta-label">核心交付物</div>\n'
            f'            <p>{render_inline(st_ov["deliverables_summary"])}</p>\n'
            '          </div>\n'
            '          <div class="stage-meta-box">\n'
            '            <div class="stage-meta-label">阶段出口门禁</div>\n'
            f'            <p>{render_inline(st_ov["exit_gate_summary"])}</p>\n'
            '          </div>\n'
            '        </div>\n'
            '      </article>'
        )

    status_pill = ov["lifecycle"]["status_template"].format(
        stage_count=stage_count,
        step_count=total_steps,
    )
    footer_text = ov["footer"].format(
        stage_count=stage_count,
        step_count=total_steps,
    )

    combined_css = f"{base_css.rstrip()}\n\n{index_css.rstrip()}"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<!-- AUTO-GENERATED FILE — DO NOT EDIT DIRECTLY. Edit content/*.json & templates/*.css, then run: python3 scripts/build.py -->
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc_text(ov["page_title"])}</title>
  <style>
{indent_block(combined_css, 4)}
  </style>
</head>
<body>

{render_topnav(site, stages, "index.html")}

  <main class="page">

    <!-- 1. Overview Header -->
    <section class="stage-header">
      <div>
        <div class="stage-kicker">
          <span class="stage-tag">{esc_text(hero["tag"])}</span>
          <span class="stage-version">{esc_text(hero["version"])}</span>
        </div>
        <h1>{render_inline(hero["title"], allow_accent=True)}</h1>
        <p class="lead">
          {render_inline(hero["lead"])}
        </p>
        <div class="header-meta">
{indent_block(chr(10).join(meta_chips), 10)}
        </div>
      </div>

      <div class="principle-card">
        <div class="principle-title"><span class="principle-dot"></span>{esc_text(ov["principles"]["title"])}</div>
        <ul class="principle-list">
{principle_items}
        </ul>
      </div>
    </section>

    <!-- 2. Five-Stage Lifecycle Quick Path -->
    <section class="lifecycle-panel">
      <div class="panel-head">
        <div>
          <h2>{esc_text(ov["lifecycle"]["title"])}</h2>
          <p>{esc_text(ov["lifecycle"]["desc"])}</p>
        </div>
        <span class="status-pill">{esc_text(status_pill)}</span>
      </div>

      <div class="lifecycle-grid">
{chr(10).join(quick_cards)}
      </div>
    </section>

    <!-- 3. Role Perspective Filter -->
    <section class="filter-toolbar" aria-label="按角色筛选全流程步骤">
      <div class="role-filter-group">
        <span class="filter-label">{esc_text(ov["filter_label"])}</span>
{chr(10).join(role_buttons)}
      </div>
      <div class="role-summary" id="roleSummary"></div>
    </section>

    <!-- 4. Stage Execution Overview & Step Directory -->
    <section class="stage-detail-list" aria-label="各阶段步骤与交付总览">

{(chr(10) * 2).join(detail_cards)}

    </section>

    <footer class="footer">
      {render_inline(footer_text)}
    </footer>

  </main>

  <script>
    const roleChips = [...document.querySelectorAll('.role-chip')];
    const stageCards = [...document.querySelectorAll('.stage-detail-card')];
    const roleSummary = document.getElementById('roleSummary');

    function applyRoleFilter(role) {{
      roleChips.forEach(c => c.classList.toggle('active', c.dataset.role === role));

      if (role === 'all') {{
        stageCards.forEach(card => {{
          card.classList.remove('stage-match-lead', 'stage-match-collab', 'stage-dim');
          const badge = card.querySelector('.stage-role-badge');
          if (badge) {{
            badge.classList.remove('visible', 'is-lead', 'is-collab');
            badge.textContent = '';
          }}
          card.querySelectorAll('.step-chip').forEach(chip => {{
            chip.classList.remove('role-lead', 'role-collab', 'role-dim');
          }});
        }});
        roleSummary.classList.remove('visible');
        roleSummary.textContent = '';
        return;
      }}

      let totalLead = 0;
      let totalCollab = 0;
      let coveredStages = 0;

      stageCards.forEach(card => {{
        let stageLead = 0;
        let stageCollab = 0;

        card.querySelectorAll('.step-chip').forEach(chip => {{
          const isLead = chip.dataset.lead === role;
          const collabs = (chip.dataset.collab || '').split(' ').filter(Boolean);
          const isCollab = !isLead && collabs.includes(role);

          chip.classList.toggle('role-lead', isLead);
          chip.classList.toggle('role-collab', isCollab);
          chip.classList.toggle('role-dim', !isLead && !isCollab);

          if (isLead) stageLead++;
          if (isCollab) stageCollab++;
        }});

        totalLead += stageLead;
        totalCollab += stageCollab;
        const involved = stageLead > 0 || stageCollab > 0;
        if (involved) coveredStages++;

        card.classList.toggle('stage-match-lead', stageLead > 0);
        card.classList.toggle('stage-match-collab', stageLead === 0 && stageCollab > 0);
        card.classList.toggle('stage-dim', !involved);

        const badge = card.querySelector('.stage-role-badge');
        if (badge) {{
          if (involved) {{
            const parts = [];
            if (stageLead) parts.push(`主责 ${{stageLead}} 步`);
            if (stageCollab) parts.push(`协作 ${{stageCollab}} 步`);
            badge.textContent = parts.join(' · ');
            badge.classList.add('visible');
            badge.classList.toggle('is-lead', stageLead > 0);
            badge.classList.toggle('is-collab', stageLead === 0 && stageCollab > 0);
          }} else {{
            badge.classList.remove('visible', 'is-lead', 'is-collab');
            badge.textContent = '';
          }}
        }}
      }});

      const label = roleChips.find(c => c.dataset.role === role)?.textContent || '';
      const parts = [];
      if (totalLead) parts.push(`主责 ${{totalLead}} 步`);
      if (totalCollab) parts.push(`协作 ${{totalCollab}} 步`);
      parts.push(`涉及 ${{coveredStages}} 个阶段`);
      roleSummary.textContent = `${{label}}：${{parts.join(' · ')}}`;
      roleSummary.classList.add('visible');
    }}

    roleChips.forEach(chip => {{
      chip.addEventListener('click', () => applyRoleFilter(chip.dataset.role));
    }});
  </script>
</body>
</html>
"""


def render_stage_html(
    site: dict[str, Any],
    stages: list[dict[str, Any]],
    stage: dict[str, Any],
    base_css: str,
    stage_css: str,
) -> str:
    roles = site["roles"]
    hero = stage["hero"]
    bp = stage["blueprint"]
    groups = stage["groups"]

    steps_by_group: dict[str, list[dict[str, Any]]] = {g["id"]: [] for g in groups}
    for step in stage["steps"]:
        steps_by_group[step["group"]].append(step)

    meta_chips = "\n".join(
        f'          <span class="meta-chip">{render_inline(chip)}</span>'
        for chip in hero["meta_chips"]
    )

    legend_pills = "\n".join(
        f'          <span class="legend-pill"><span class="legend-dot dot-{esc_attr(item["type"])}"></span>{esc_text(item["label"])}</span>'
        for item in bp["legend"]
    )

    route_cols: list[str] = []
    for grp in groups:
        badge_html = (
            f'\n            <span class="parallel-badge">{esc_text(grp["badge"])}</span>'
            if grp.get("badge")
            else ""
        )
        node_blocks: list[str] = []
        for step in steps_by_group[grp["id"]]:
            bar_type = step.get("route_place_type", step["place"]["type"])
            route_title = step.get("route_title", step["title"])
            route_sub_html = (
                f'\n                  <div class="route-node-sub">{esc_text(step["route_sub"])}</div>'
                if step.get("route_sub")
                else ""
            )
            owner_short = roles[step["lead"]]["short_name"]
            node_blocks.append(
                f'            <a class="route-node" href="#{esc_attr(step["id"])}" data-jump="{esc_attr(step["id"])}">\n'
                '              <div class="route-node-left">\n'
                f'                <span class="place-bar bar-{esc_attr(bar_type)}"></span>\n'
                '                <div>\n'
                f'                  <div class="route-node-no">{esc_text(step["no"])}</div>\n'
                f'                  <div class="route-node-name">{esc_text(route_title)}</div>'
                f'{route_sub_html}\n'
                '                </div>\n'
                '              </div>\n'
                f'              <span class="route-node-owner">{esc_text(owner_short)}</span>\n'
                '            </a>'
            )

        route_cols.append(
            f'        <!-- Group {esc_text(grp["id"])} -->\n'
            '        <div class="route-col">\n'
            '          <div class="route-col-head">\n'
            f'            <div class="route-col-title"><span class="group-letter">{esc_text(grp["id"])}</span>{esc_text(grp["title"])}</div>'
            f'{badge_html}\n'
            '          </div>\n'
            '          <div class="route-nodes">\n'
            + "\n".join(node_blocks)
            + "\n          </div>\n"
            '        </div>'
        )

    role_buttons = ['        <button class="role-chip active" data-role="all">全部角色</button>']
    for rid in stage["filter_roles"]:
        role_buttons.append(
            f'        <button class="role-chip" data-role="{esc_attr(rid)}">{esc_text(roles[rid]["name"])}</button>'
        )

    phase_sections: list[str] = []
    for grp in groups:
        phase_badge = grp.get("phase_badge") or f'GROUP {grp["id"]}'
        step_blocks: list[str] = []
        for step in steps_by_group[grp["id"]]:
            lead_name = roles[step["lead"]]["name"]
            collab_attr = " ".join(step["collab"])
            open_attr = " open" if step.get("default_open") else ""
            place = step["place"]

            csc_html = ""
            if step.get("csc"):
                csc = step["csc"]
                pills = "\n".join(
                    f'                <span class="csc-pill">{esc_text(pg["name"])} <small>{esc_text(pg["path"])}</small></span>'
                    for pg in csc["pages"]
                )
                gap_html = (
                    '\n                <div class="csc-gap-note">\n'
                    f'                  {render_inline(csc["gap_note"])}\n'
                    '                </div>'
                    if csc.get("gap_note")
                    else ""
                )
                csc_html = (
                    '              <div class="csc-strip">\n'
                    f'                <span class="csc-strip-label">{esc_text(csc["label"])}</span>\n'
                    f'{pills}{gap_html}\n'
                    '              </div>\n\n'
                )

            flow_items = "\n".join(
                f"                  <li>{render_inline(item)}</li>" for item in step["flows"]
            )
            branch_cards = "\n".join(
                f'                  <div class="branch-card branch-{esc_attr(br["tone"])}">\n'
                f'                    <strong>{render_inline(br["title"])}</strong>\n'
                f'                    {render_inline(br["detail"])}\n'
                '                  </div>'
                for br in step["branches"]
            )

            role_rows = [
                f'                  <div class="role-kv-row"><dt>主责</dt><dd>{esc_text(lead_name)}</dd></div>'
            ]
            if step["collab"]:
                collab_names = "、".join(roles[r]["name"] for r in step["collab"])
                role_rows.append(
                    f'                  <div class="role-kv-row"><dt>协作</dt><dd>{esc_text(collab_names)}</dd></div>'
                )
            if step.get("customer_role"):
                role_rows.append(
                    f'                  <div class="role-kv-row"><dt>客户侧</dt><dd>{render_inline(step["customer_role"])}</dd></div>'
                )
            for er in step.get("extra_roles", []):
                role_rows.append(
                    f'                  <div class="role-kv-row"><dt>{esc_text(er["label"])}</dt><dd>{render_inline(er["value"])}</dd></div>'
                )

            input_items = "\n".join(
                f"                      <li>{render_inline(item)}</li>" for item in step["inputs"]
            )
            output_items = "\n".join(
                f"                      <li>{render_inline(item)}</li>" for item in step["outputs"]
            )
            dod_items = "\n".join(
                f'                  <div class="dod-item">{render_inline(item)}</div>'
                for item in step["dod"]
            )
            redline_items = "\n".join(
                f"                <span>{render_inline(item)}</span>"
                for item in step["redlines"]
            )

            step_blocks.append(
                f'        <!-- {esc_text(step["no"])} -->\n'
                f'        <details class="exec-step" id="{esc_attr(step["id"])}" '
                f'data-lead="{esc_attr(step["lead"])}" data-collab="{esc_attr(collab_attr)}"{open_attr}>\n'
                '          <summary>\n'
                f'            <div class="step-num">{esc_text(step["no"])}</div>\n'
                '            <div class="step-head-main">\n'
                '              <div class="step-title-row">\n'
                f'                <h3>{esc_text(step["title"])}</h3>\n'
                '                <span class="role-flag lead-flag">本角色主责</span>\n'
                '                <span class="role-flag collab-flag">本角色协作</span>\n'
                '              </div>\n'
                f'              <p class="step-desc">{render_inline(step["desc"])}</p>\n'
                '              <div class="step-meta-row">\n'
                f'                <span class="meta-tag tag-owner">主责：{esc_text(lead_name)}</span>\n'
                f'                <span class="meta-tag tag-place-{esc_attr(place["type"])}">{esc_text(place["label"])}</span>\n'
                f'                <span class="meta-tag tag-output">产出：{esc_text(step["output_tag"])}</span>\n'
                '              </div>\n'
                '            </div>\n'
                '            <div class="chevron">\n'
                f'              {CHEVRON_SVG}\n'
                '            </div>\n'
                '          </summary>\n\n'
                '          <div class="exec-body">\n'
                '            <div class="exec-main">\n'
                f'{csc_html}'
                '              <div>\n'
                f'                <h4 class="sub-title">{esc_text(step["flow_title"])}</h4>\n'
                '                <ol class="flow-list">\n'
                f'{flow_items}\n'
                '                </ol>\n'
                '              </div>\n\n'
                '              <div>\n'
                f'                <h4 class="sub-title">{esc_text(step["branch_title"])}</h4>\n'
                '                <div class="branch-grid">\n'
                f'{branch_cards}\n'
                '                </div>\n'
                '              </div>\n'
                '            </div>\n\n'
                '            <div class="exec-side">\n'
                '              <div class="side-section">\n'
                '                <h4 class="sub-title">角色协同</h4>\n'
                '                <dl class="role-kv">\n'
                + "\n".join(role_rows)
                + "\n                </dl>\n"
                '              </div>\n\n'
                '              <div class="side-section">\n'
                '                <h4 class="sub-title">输入与产出</h4>\n'
                '                <div class="io-grid">\n'
                '                  <div class="io-col">\n'
                '                    <h5>输入材料</h5>\n'
                '                    <ul>\n'
                f'{input_items}\n'
                '                    </ul>\n'
                '                  </div>\n'
                '                  <div class="io-col">\n'
                '                    <h5>阶段产出</h5>\n'
                '                    <ul>\n'
                f'{output_items}\n'
                '                    </ul>\n'
                '                  </div>\n'
                '                </div>\n'
                '              </div>\n\n'
                '              <div class="side-section">\n'
                '                <h4 class="sub-title">过关验收标准</h4>\n'
                '                <div class="dod-list">\n'
                f'{dod_items}\n'
                '                </div>\n'
                '              </div>\n'
                '            </div>\n\n'
                '            <div class="step-redline">\n'
                '              <span class="step-redline-label">红线与避坑</span>\n'
                '              <div class="step-redline-items">\n'
                f'{redline_items}\n'
                '              </div>\n'
                '            </div>\n'
                '          </div>\n'
                '        </details>'
            )

        phase_sections.append(
            f'    <!-- ===== GROUP {esc_text(grp["id"])}: {esc_text(grp["title"])} ===== -->\n'
            '    <section class="phase">\n'
            '      <div class="phase-head">\n'
            f'        <span class="phase-badge">{esc_text(phase_badge)}</span>\n'
            f'        <h2>{esc_text(grp["title"])}</h2>\n'
            f'        <span class="phase-desc">{render_inline(grp["desc"])}</span>\n'
            '        <div class="phase-line"></div>\n'
            '      </div>\n\n'
            '      <div class="steps">\n'
            + "\n\n".join(step_blocks)
            + "\n      </div>\n"
            '    </section>'
        )

    eg = stage["exit_gate"]
    gate_items = "\n".join(
        f'          <div class="gate-item">{render_inline(item)}</div>'
        for item in eg["items"]
    )
    nxt = eg["next"]

    route_vars_css = (
        ":root {\n"
        f'  --route-grid-cols: {bp["grid_columns"]};\n'
        f'  --route-tablet-cols: {bp.get("tablet_columns", 1)};\n'
        "}"
    )
    combined_css = f"{base_css.rstrip()}\n\n{stage_css.rstrip()}\n\n{route_vars_css}"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<!-- AUTO-GENERATED FILE — DO NOT EDIT DIRECTLY. Edit content/{esc_text(stage["slug"])}.json & templates/*.css, then run: python3 scripts/build.py -->
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc_text(stage["page_title"])}</title>
  <style>
{indent_block(combined_css, 4)}
  </style>
</head>
<body>

{render_topnav(site, stages, f'{stage["slug"]}.html')}

  <main class="page">

    <!-- 1. Stage Header -->
    <section class="stage-header">
      <div>
        <div class="stage-kicker">
          <span class="stage-tag">{esc_text(hero["tag"])}</span>
          <span class="stage-version">{esc_text(hero["version"])}</span>
        </div>
        <h1>{render_inline(hero["title"], allow_accent=True)}</h1>
        <p class="lead">
          {render_inline(hero["lead"])}
        </p>
        <div class="header-meta">
{meta_chips}
        </div>
      </div>
    </section>

    <!-- 2. Execution Blueprint -->
    <section class="blueprint">
      <div class="blueprint-head">
        <div>
          <h2>{esc_text(bp["title"])}</h2>
          <p>{render_inline(bp["desc"])}</p>
        </div>
        <div class="place-legend">
{legend_pills}
        </div>
      </div>

      <div class="route-grid">
{(chr(10) * 2).join(route_cols)}
      </div>
    </section>

    <!-- 3. Role Perspective Filter Bar -->
    <div class="control-bar" aria-label="按角色视角筛选步骤">
      <div class="role-group">
        <span class="control-label">按角色视角查看</span>
{chr(10).join(role_buttons)}
      </div>
      <div class="bar-right">
        <span class="role-summary" id="roleSummary"></span>
        <button class="tool-btn" id="expandAll">全部展开</button>
        <button class="tool-btn" id="collapseAll">全部收起</button>
      </div>
    </div>

{(chr(10) * 2).join(phase_sections)}

    <!-- Stage Exit Gate -->
    <section class="exit-gate">
      <div>
        <h2>{esc_text(eg["title"])}</h2>
        <p>{render_inline(eg["desc"])}</p>
        <div class="gate-grid">
{gate_items}
        </div>
      </div>

      <a class="next-stage-card" href="{esc_attr(nxt["href"])}">
        <small>{esc_text(nxt["kicker"])}</small>
        <strong>{esc_text(nxt["title"])}</strong>
        <span>{render_inline(nxt["desc"])}</span>
      </a>
    </section>

    <footer class="footer">
      {render_inline(stage["footer"])}
    </footer>

  </main>

  <script>
    const roleChips = [...document.querySelectorAll('.role-chip')];
    const stepCards = [...document.querySelectorAll('.exec-step')];
    const roleSummary = document.getElementById('roleSummary');

    function applyRoleFilter(role) {{
      roleChips.forEach(c => c.classList.toggle('active', c.dataset.role === role));

      if (role === 'all') {{
        stepCards.forEach(step => {{
          step.classList.remove('role-lead', 'role-collab', 'role-dim');
        }});
        roleSummary.classList.remove('visible');
        roleSummary.textContent = '';
        return;
      }}

      let leadCount = 0;
      let collabCount = 0;

      stepCards.forEach(step => {{
        const isLead = step.dataset.lead === role;
        const collabs = (step.dataset.collab || '').split(' ').filter(Boolean);
        const isCollab = !isLead && collabs.includes(role);

        step.classList.toggle('role-lead', isLead);
        step.classList.toggle('role-collab', isCollab);
        step.classList.toggle('role-dim', !isLead && !isCollab);

        if (isLead) leadCount++;
        if (isCollab) collabCount++;
      }});

      const activeLabel = roleChips.find(c => c.dataset.role === role)?.textContent || '';
      const parts = [];
      if (leadCount) parts.push(`主责 ${{leadCount}} 步`);
      if (collabCount) parts.push(`协作 ${{collabCount}} 步`);
      roleSummary.textContent = `${{activeLabel}}：${{parts.join(' · ') || '暂无直接步骤'}}`;
      roleSummary.classList.add('visible');
    }}

    roleChips.forEach(chip => {{
      chip.addEventListener('click', () => applyRoleFilter(chip.dataset.role));
    }});

    function focusStepById(targetId, smooth = true) {{
      if (!targetId) return false;
      const target = document.getElementById(targetId);
      if (!target || !target.classList.contains('exec-step')) return false;
      target.open = true;
      target.scrollIntoView({{ behavior: smooth ? 'smooth' : 'auto', block: 'start' }});
      target.classList.remove('pulse');
      void target.offsetWidth;
      target.classList.add('pulse');
      return true;
    }}

    // Blueprint route node click -> expand target step & subtle focus pulse
    document.querySelectorAll('[data-jump]').forEach(link => {{
      link.addEventListener('click', (e) => {{
        const targetId = link.dataset.jump;
        if (focusStepById(targetId, true)) {{
          e.preventDefault();
          history.replaceState(null, '', `#${{targetId}}`);
        }}
      }});
    }});

    // Deep-link from index.html (#step-XX-YY) -> auto-expand & highlight
    function handleHashTarget(smooth = false) {{
      const id = decodeURIComponent(window.location.hash.replace(/^#/, ''));
      if (id) focusStepById(id, smooth);
    }}
    window.addEventListener('hashchange', () => handleHashTarget(true));
    if (window.location.hash) {{
      requestAnimationFrame(() => handleHashTarget(false));
    }}

    document.getElementById('expandAll').addEventListener('click', () => {{
      stepCards.forEach(s => {{ s.open = true; }});
    }});

    document.getElementById('collapseAll').addEventListener('click', () => {{
      stepCards.forEach(s => {{ s.open = false; }});
    }});

    // Expand all steps when printing, restore afterwards
    let savedOpenState = [];
    window.addEventListener('beforeprint', () => {{
      savedOpenState = stepCards.map(s => s.open);
      stepCards.forEach(s => {{ s.open = true; }});
    }});
    window.addEventListener('afterprint', () => {{
      stepCards.forEach((s, i) => {{ s.open = savedOpenState[i] ?? false; }});
    }});
  </script>
</body>
</html>
"""


def load_and_validate() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    site = load_json(CONTENT_DIR / "site.json")
    errors: list[str] = []
    validate_site(site, errors)

    valid_roles = set(site.get("roles", {}).keys()) if isinstance(site.get("roles"), dict) else set()
    stages: list[dict[str, Any]] = []
    seen_step_ids: set[str] = set()

    for slug in site.get("stages", []):
        stage_data = load_json(CONTENT_DIR / f"{slug}.json")
        validate_stage(slug, stage_data, valid_roles, seen_step_ids, errors)
        stages.append(stage_data)

    if errors:
        print(f"[校验失败] 共发现 {len(errors)} 处问题：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        raise SystemExit(1)

    return site, stages


def display_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(ROOT_DIR))
    except ValueError:
        return str(path)


def build_outputs(
    site: dict[str, Any],
    stages: list[dict[str, Any]],
    out_dir: Path = DOCS_DIR,
) -> dict[Path, str]:
    base_css = (TEMPLATES_DIR / "base.css").read_text(encoding="utf-8")
    index_css = (TEMPLATES_DIR / "index.css").read_text(encoding="utf-8")
    stage_css = (TEMPLATES_DIR / "stage.css").read_text(encoding="utf-8")

    outputs: dict[Path, str] = {
        out_dir / "index.html": render_index_html(site, stages, base_css, index_css)
    }
    for stage in stages:
        outputs[out_dir / f'{stage["slug"]}.html'] = render_stage_html(
            site, stages, stage, base_css, stage_css
        )
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description="构建金刚云客户接入 SOP 静态 HTML 页面")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DOCS_DIR,
        help="输出目录（默认：docs/；GitHub Pages 构建可设为 _site）",
    )
    parser.add_argument(
        "--nojekyll",
        action="store_true",
        help="在输出目录写入空 .nojekyll 文件（用于 GitHub Pages 跳过 Jekyll 处理）",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="检查目标目录 HTML 是否与源码完全同步，不写入文件")
    mode.add_argument("--validate-only", action="store_true", help="仅校验 content/*.json，不生成 HTML")
    args = parser.parse_args()

    out_dir = args.out_dir if args.out_dir.is_absolute() else (ROOT_DIR / args.out_dir)

    site, stages = load_and_validate()
    total_steps = sum(len(st["steps"]) for st in stages)

    if args.validate_only:
        print(f"[校验通过] {len(stages)} 个阶段、共 {total_steps} 个步骤、{len(site['roles'])} 类角色，内容合法。")
        return 0

    outputs = build_outputs(site, stages, out_dir=out_dir)

    if args.check:
        out_of_sync: list[str] = []
        for path, expected in outputs.items():
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                out_of_sync.append(display_path(path))
        if out_of_sync:
            print("[检查未通过] 以下 HTML 页面与 content/ 或 templates/ 不一致：", file=sys.stderr)
            for rel in out_of_sync:
                print(f"  - {rel}", file=sys.stderr)
            print("请运行 `python3 scripts/build.py` 重新生成。", file=sys.stderr)
            return 1
        print(f"[检查通过] {len(outputs)} 个 HTML 页面均与内容源完全同步（{len(stages)} 阶段 / {total_steps} 步）。")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    for path, content in outputs.items():
        path.write_text(content, encoding="utf-8")
        print(f"  ✓ 生成 {display_path(path)} ({len(content):,} chars)")

    if args.nojekyll:
        nojekyll_path = out_dir / ".nojekyll"
        nojekyll_path.write_text("", encoding="utf-8")
        print(f"  ✓ 生成 {display_path(nojekyll_path)}")

    print(f"[构建完成] 已生成 {len(outputs)} 个自包含 HTML 页面（{len(stages)} 阶段 / {total_steps} 步）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
