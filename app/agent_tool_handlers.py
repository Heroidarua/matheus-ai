"""Concrete ADA-M tool handlers, isolated from the HTTP/SSE route.

The route supplies session-scoped services and callbacks through a context object.
This module deliberately has no FastAPI Request, response, database, or SSE imports.
"""
from __future__ import annotations

import re
from typing import Any


def build_agent_tool_handlers(ctx: Any) -> dict[str, Any]:
    """Build the allow-listed handlers for one execution context."""
    async def execute_generate_image(prompt: str, style: str, **_ignored: Any) -> dict[str, Any]:
        ctx.loop_status["status"] = "Gerando imagem…"
        try:
            image_result = await ctx.generate_image_for_agent(
                prompt, style, rate_limit_key=str(ctx.session_id)
            )
            ctx.emit_image(
                image_result.image_data, image_result.mime_type,
                prompt, image_result.model,
            )
            result = {
                "ok": True,
                "mime_type": image_result.mime_type,
                "model": image_result.model,
                "delivered_to_chat": True,
            }
            ctx.events.append({
                "step": ctx.get_step_count(), "tool": "generate_image", "ok": True,
                "model": image_result.model, "mime_type": image_result.mime_type,
            })
            return result
        except ctx.image_error_type as image_error:
            ctx.events.append({
                "step": ctx.get_step_count(), "tool": "generate_image", "ok": False,
                "error": str(getattr(image_error, "status_code", "image_error")),
            })
            return {"ok": False, "error": str(getattr(image_error, "detail", image_error))[:400]}

    async def execute_web_search(query: str, limit: int, **_ignored: Any) -> dict[str, Any]:
        ctx.loop_status["status"] = "Pesquisando…"
        result = await ctx.tool_web_search(query, limit)
        known_urls = {item.get("url") for item in ctx.sources}
        for item in result.get("results", []):
            if item.get("url") not in known_urls:
                ctx.sources.append(item)
                known_urls.add(item.get("url"))
        return result

    async def execute_spiderfoot_scan(target: str, **_ignored: Any) -> dict[str, Any]:
        requested_target = ctx.extract_spiderfoot_target(str(ctx.job_task))
        if (
            not ctx.is_authorized_spiderfoot_request(str(ctx.job_task))
            or requested_target != target
        ):
            return {
                "ok": False,
                "error": "SpiderFoot bloqueado: exige autorização explícita e correspondência exata com o alvo único do pedido original.",
            }
        ctx.loop_status["status"] = "Investigando com SpiderFoot…"
        result = await ctx.run_spiderfoot_scan(target)
        ctx.events.append({
            "step": ctx.get_step_count(), "tool": "spiderfoot_scan",
            "target": target, "ok": bool(result.get("ok")),
            "scan_id": result.get("scan_id"), "status": result.get("status"),
            "total_events": result.get("total_events"),
        })
        return result

    def execute_calculate(expression: str, **_ignored: Any) -> dict[str, Any]:
        ctx.loop_status["status"] = "Calculando…"
        return {"ok": True, "result": ctx.calcular_seguro(expression)}

    async def execute_browser(action: str, **browser_args: Any) -> dict[str, Any]:
        ctx.loop_status["status"] = "Navegando…"
        result = await ctx.tool_browser_action(
            ctx.browser_session_id, action=action, **browser_args
        )
        action_confirmed = bool(result.get("ok") and not result.get("fallback_used"))
        if action == "open":
            action_confirmed = action_confirmed and bool(result.get("url"))
        elif action == "inspect":
            action_confirmed = action_confirmed and isinstance(result.get("elements"), list)
        elif action == "scroll":
            action_confirmed = action_confirmed and all(
                isinstance(result.get(key), (int, float)) and not isinstance(result.get(key), bool)
                for key in ("requested_delta_y", "scroll_y_before", "scroll_y_after", "actual_delta_y")
            )
        if action_confirmed and action in ctx.required_browser_steps:
            ctx.completed_browser_steps.add(action)
        if result.get("uncertain"):
            return result
        if not result.get("ok") and action == "open" and browser_args.get("url"):
            browser_error = result.get("error", "Falha desconhecida no Chromium")
            fallback = await ctx.tool_web_fetch(browser_args["url"])
            if fallback.get("ok"):
                result = {
                    "ok": True,
                    "fallback_used": "web_fetch",
                    "browser_interaction_available": False,
                    "browser_error": browser_error,
                    "url": fallback.get("url", browser_args["url"]),
                    "text": fallback.get("text", ""),
                    "note": "O Chromium falhou ao abrir a página. O texto foi obtido por web_fetch em modo somente leitura; cliques, formulários e navegação interativa não foram executados.",
                }
        return result

    async def execute_create_file(name: str, content: str, **_ignored: Any) -> dict[str, Any]:
        ctx.loop_status["status"] = "Gerando arquivo para download…"
        try:
            file_metadata = await ctx.asyncio.to_thread(
                ctx.create_generated_file, ctx.session_id, name, content
            )
            ctx.generated_files.append(file_metadata)
            ctx.emit_file(file_metadata)
            ctx.events.append({
                "step": ctx.get_step_count(), "tool": "create_file", "ok": True,
                "file_name": file_metadata["file_name"], "file_id": file_metadata["id"],
            })
            return {"ok": True, "file": file_metadata}
        except Exception as file_error:
            ctx.events.append({
                "step": ctx.get_step_count(), "tool": "create_file", "ok": False,
                "file_name": name, "error": type(file_error).__name__,
            })
            return {
                "ok": False,
                "uncertain": not isinstance(file_error, (ValueError, TypeError)),
                "error": str(file_error)[:400],
            }

    async def execute_terminal(command: str, **_ignored: Any) -> dict[str, Any]:
        if not ctx.is_terminal_tool_call_authorized(
            str(ctx.job_task), command, terminal_required=ctx.terminal_required
        ):
            return {
                "ok": False,
                "error": "Terminal bloqueado: a tarefa original não autoriza este comando ou ele excede as permissões de auditoria somente leitura.",
            }
        ctx.loop_status["status"] = f"Executando comando de terminal {ctx.get_terminal_calls_this_run()}…"
        ctx.emit_event({
            "phase": "start", "step": ctx.get_step_count(),
            "command": ctx.redact_terminal_preview(command),
            "status": "Comando enviado ao executor real. Aguardando a saída.",
        })
        result = await ctx.run_terminal_command(
            ctx.terminal_session, command, on_event=ctx.forward_terminal_event
        )
        ctx.emit_event({
            "phase": "result", "step": ctx.get_step_count(),
            "stdout": ctx.redact_terminal_preview(result.get("stdout")),
            "stderr": ctx.redact_terminal_preview(result.get("stderr")),
            "exit_code": result.get("exit_code"), "ok": result.get("ok"),
            "error": ctx.redact_terminal_preview(result.get("error")),
            "status": result.get("message") or result.get("error") or "",
        })
        print(f"[webloop] terminal step={ctx.get_terminal_calls_total()} total -> {str(result)[:300]}")
        return result

    async def execute_web_fetch(url: str, **_ignored: Any) -> dict[str, Any]:
        if len(ctx.fetched_urls) >= ctx.web_max_fetches:
            return {"ok": False, "error": "Limite de 5 páginas lidas nesta pergunta atingido"}
        ctx.loop_status["status"] = "Lendo a página…"
        ctx.fetched_urls.add(url)
        result = await ctx.tool_web_fetch(url)
        if not result.get("ok") and re.search(
            r"Timeout|HTTP (?:502|503|504)|ConnectError|ReadError|RemoteProtocolError",
            str(result.get("error", "")),
            re.IGNORECASE,
        ):
            fetch_error = result.get("error", "Falha transitória na leitura")
            browser_fallback = await ctx.tool_browser_action(ctx.browser_session_id, "open", url=url)
            if browser_fallback.get("ok"):
                result = {
                    "ok": True,
                    "fallback_used": "browser",
                    "web_fetch_error": fetch_error,
                    "browser_result": browser_fallback,
                    "note": "web_fetch falhou; a página foi aberta pelo Chromium como alternativa.",
                }
        return result

    return {
        "generate_image": execute_generate_image,
        "web_search": execute_web_search,
        "spiderfoot_scan": execute_spiderfoot_scan,
        "calculate": execute_calculate,
        "browser": execute_browser,
        "create_file": execute_create_file,
        "terminal": execute_terminal,
        "web_fetch": execute_web_fetch,
    }
