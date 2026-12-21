"""Transport-neutral formatting helpers shared by chat and background agent runtimes."""
from __future__ import annotations

from typing import Any


FILE_TOOL_INSTRUCTION = (
    "FERRAMENTA DE ARQUIVOS create_file: quando o usuário pedir um arquivo para baixar, "
    "crie o arquivo de verdade usando uma chamada JSON EXCLUSIVA no formato "
    '{"tool":"create_file","args":{"name":"relatorio.pdf","content":"conteúdo"}}. '
    "Não diga que criou antes de receber ok=true. Formatos: TXT, MD, CSV, JSON, HTML, XML, PY, JS, CSS, YAML, SQL, LOG, PDF, DOCX, XLSX e PPTX. "
    "Para PDF e DOCX, envie texto com títulos Markdown (#, ##, ###). "
    'Para XLSX, content deve ser JSON no formato {"sheets":[{"name":"Dados","rows":[["Coluna"],["Valor"]]}]}. '
    'Para PPTX, content deve ser JSON no formato {"slides":[{"title":"Título","bullets":["Ponto 1"]}]}. '
    "Crie somente os arquivos distintos que o usuário pediu explicitamente. Se pediu um único arquivo, faça uma única chamada create_file e encerre a tarefa imediatamente após receber ok=true. Não crie arquivos de exemplo ou arquivos extras. "
    "A resposta final deve informar que os links de download aparecerão no chat."
)


def build_terminal_output_event(event: dict[str, Any], redact: Any) -> dict[str, Any] | None:
    """Normalize executor output for either SSE or a background event sink."""
    if event.get("event") != "output":
        return None
    return {
        "phase": "output",
        "stream": event.get("stream", "stdout"),
        "text": redact(event.get("text", "")),
    }


def format_terminal_reply(result: dict[str, Any]) -> str:
    """Render a terminal result without depending on FastAPI or SSE."""
    if result.get("status") == "started" and result.get("completion_confirmed") is False:
        return (
            "🟡 **Instalação administrativa iniciada na VPS.**\n\n"
            + str(result.get("message") or "A solicitação foi aceita.")
            + "\n\nA tarefa está rodando em segundo plano. O início foi confirmado, mas a conclusão ainda NÃO foi verificada."
        )
    if result.get("error"):
        return "❌ **O terminal não conseguiu executar o comando.**\n\n" + str(result["error"])
    stdout = str(result.get("stdout") or "")
    stderr = str(result.get("stderr") or "")
    output = stdout
    if stderr:
        output += ("\n" if output else "") + "[stderr]\n" + stderr
    if not output:
        output = "(comando executado sem saída)"
    exit_code = result.get("exit_code", 0)
    heading = (
        "✅ **Comando executado no terminal Linux isolado.**"
        if exit_code == 0
        else "⚠️ **Comando executado, mas terminou com erro.**"
    )
    return (
        heading + "\n\n" + output[:10000]
        + f"\n\nCódigo de saída: {exit_code}\nWorkspace: {result.get('workspace', '/home/ada-runner/workspace')}"
    )


def build_tool_execution_event(
    name: str, arguments: dict[str, Any], result: Any, step: int
) -> dict[str, Any]:
    """Build a serializable tool result event without transport dependencies."""
    is_mapping = isinstance(result, dict)
    return {
        "step": step,
        "tool": name,
        "action": arguments.get("action") if name == "browser" else None,
        "command": arguments.get("command") if name == "terminal" else None,
        "ok": bool(result.get("ok", True)) if is_mapping else True,
        "exit_code": result.get("exit_code") if is_mapping else None,
        "error": result.get("error") if is_mapping else None,
        "browser_evidence": ({
            "url": result.get("url"),
            "title": result.get("title"),
            "requested_delta_y": result.get("requested_delta_y"),
            "scroll_y_before": result.get("scroll_y_before"),
            "scroll_y_after": result.get("scroll_y_after"),
            "actual_delta_y": result.get("actual_delta_y"),
            "scrolled": result.get("scrolled"),
            "visible_text": str(result.get("visible_text") or "")[:1200],
            "elements": (result.get("elements") or [])[:12]
            if isinstance(result.get("elements"), list) else [],
        } if name == "browser" and is_mapping else None),
    }
