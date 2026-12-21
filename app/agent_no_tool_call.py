"""Transport-neutral recovery and completion decisions for model turns without tool calls."""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass(slots=True)
class AgentNoToolCallContext:
    task: str
    content: str
    data: dict[str, Any]
    messages: list[dict[str, Any]]
    state: dict[str, Any]
    required_browser_steps: list[str]
    completed_browser_steps: set[str]
    generated_files: list[dict[str, Any]]
    events: list[dict[str, Any]]
    session_id: str
    job_id: str | None
    document_download_requested: bool
    terminal_required: bool
    terminal_calls_this_run: int
    recovery_max_attempts: int
    persist_job: Callable[[str], Awaitable[None]]
    create_generated_file: Callable[..., Any]
    publish_generated_file: Callable[[dict[str, Any]], Any]
    publish_progress: Callable[[dict[str, Any]], Any]
    extract_document_content: Callable[[str], str | None]
    is_substantive_document_content: Callable[[str], bool]
    is_file_creation_request: Callable[[str], bool]
    is_document_download_request: Callable[[str], bool]
    looks_like_tool_call: Callable[[str], bool]
    set_pause_reason: Callable[[str], None]
    set_step_count: Callable[[int], None]


@dataclass(slots=True)
class AgentNoToolCallResult:
    continue_loop: bool
    reply: str = ""
    data: dict[str, Any] | None = None


async def resolve_agent_no_tool_call(ctx: AgentNoToolCallContext) -> AgentNoToolCallResult:
    """Resolve browser recovery, generated-file fallback, malformed calls and final text."""
    state = ctx.state
    content = str(ctx.content or "")
    pending = [a for a in ctx.required_browser_steps if a not in ctx.completed_browser_steps]
    if ctx.required_browser_steps:
        recent_browser_actions = [
            (event.get("action"), bool(event.get("ok")))
            for event in ctx.events
            if isinstance(event, dict) and event.get("tool") == "browser"
        ][-8:]
        print(
            "[agent_browser_validation] "
            f"job_id={ctx.job_id!r} "
            f"required={list(ctx.required_browser_steps)!r} "
            f"completed={sorted(ctx.completed_browser_steps)!r} "
            f"pending={pending!r} "
            f"recovery_attempts={int(state.get('browser_recovery_attempts', 0))} "
            f"recent_browser_actions={recent_browser_actions!r}"
        )
    if pending:
        action = pending[0]
        attempts = int(state.get("browser_recovery_attempts", 0))
        if attempts < ctx.recovery_max_attempts:
            state["browser_recovery_attempts"] = attempts + 1
            if content:
                ctx.messages.append({
                    "role": "assistant",
                    "content": "A resposta anterior foi rejeitada pelo validador de chamadas; nenhuma ferramenta foi executada.",
                })
            ctx.messages.append({
                "role": "system",
                "content": (
                    "A tarefa solicitou uma ação real no navegador que ainda NÃO foi confirmada. "
                    f"A próxima ação obrigatória é browser action={action!r}. "
                    "Não responda com o texto extraído anteriormente e não declare a tarefa concluída. "
                    "Emita APENAS uma chamada JSON válida para a ferramenta browser, execute essa ação "
                    "e aguarde o resultado. Não invente resultados."
                ),
            })
            await ctx.persist_job("running")
            return AgentNoToolCallResult(continue_loop=True)
        return AgentNoToolCallResult(
            False,
            "⚠️ **Não consegui concluir a navegação solicitada.** "
            f"Ação ainda não confirmada: '{action}'. "
            "A resposta textual do modelo não foi tratada como execução do navegador. "
            "Verifique a conexão do Chromium e tente novamente.",
            ctx.data,
        )

    if ctx.document_download_requested and not ctx.generated_files:
        document = ctx.extract_document_content(content)
        body = document or content
        if ctx.is_substantive_document_content(body):
            name = (
                "redacao-ada-m.pdf"
                if re.search(r"\b(reda[cç][aã]o|ensaio|disserta[cç][aã]o)\b", ctx.task, re.IGNORECASE)
                else "documento-ada-m.pdf"
            )
            try:
                metadata = await asyncio.to_thread(
                    ctx.create_generated_file, ctx.session_id, name, body.strip()
                )
                ctx.generated_files.append(metadata)
                ctx.publish_generated_file(metadata)
                ctx.events.append({
                    "step": int(state.get("step_count", 0)) + 1,
                    "tool": "create_file", "ok": True,
                    "file_name": metadata.get("file_name", name),
                    "file_id": metadata.get("id"),
                    "execution": "document_content_autosave",
                })
                state["step_count"] = int(state.get("step_count", 0)) + 1
                ctx.set_step_count(state["step_count"])
                ctx.data["generated_files"] = ctx.generated_files
                reply = (
                    content.strip() + "\n\n---\n\n✅ **PDF criado com sucesso:** "
                    + str(metadata.get("file_name", name))
                    + ". O link para baixar está logo abaixo desta resposta."
                )
                if ctx.job_id:
                    ctx.messages.append({"role": "assistant", "content": reply})
                    await ctx.persist_job("completed")
                return AgentNoToolCallResult(False, reply, ctx.data)
            except Exception as exc:
                print(f"[document_download] create failed ({type(exc).__name__}): {str(exc)[:240]}")
                if not isinstance(exc, (ValueError, TypeError)):
                    ctx.state["pending_tool"] = {"name": "create_file", "args": {"name": name}}
                    reason = "A criação do PDF teve resultado incerto; confira se o arquivo foi salvo antes de repetir."
                    ctx.set_pause_reason(reason)
                    await ctx.persist_job("paused")
                    return AgentNoToolCallResult(
                        False,
                        "⚠️ O armazenamento não confirmou a criação do PDF. O arquivo pode ter sido salvo; "
                        "verifique a lista de arquivos antes de autorizar uma nova tentativa. A tarefa foi pausada.",
                        ctx.data,
                    )
                return AgentNoToolCallResult(
                    False,
                    "❌ Não consegui salvar o PDF por um erro de validação. Nenhum sucesso foi informado.",
                    ctx.data,
                )
        attempts = int(state.get("document_content_attempts", 0))
        if attempts < 2:
            state["document_content_attempts"] = attempts + 1
            if content:
                ctx.messages.append({"role": "assistant", "content": content[:8000]})
            ctx.messages.append({
                "role": "system",
                "content": (
                    "O usuário pediu um documento para download, mas você ainda NÃO forneceu o conteúdo do documento. "
                    "Não diga que terminou, não afirme que criou PDF e não mencione link. "
                    "Agora escreva o documento completo, com título e pelo menos quatro parágrafos substanciais "
                    "(mínimo de 100 palavras e 500 caracteres), diretamente como conteúdo final em português. "
                    "Não inclua introduções sobre o que você vai fazer nem confirmações de sucesso. "
                    "O backend converterá esse conteúdo em PDF e anexará o link somente após salvar o arquivo."
                ),
            })
            await ctx.persist_job("running")
            return AgentNoToolCallResult(continue_loop=True)
        return AgentNoToolCallResult(
            False,
            "❌ Não consegui produzir conteúdo suficiente para montar o documento. "
            "Nenhum PDF foi criado e nenhum link de download foi gerado.",
            ctx.data,
        )

    attempted = ctx.looks_like_tool_call(content)
    file_task = ctx.is_file_creation_request(ctx.task) or ctx.is_document_download_request(ctx.task)
    if file_task and not ctx.document_download_requested and not ctx.generated_files:
        plain = content.strip()
        fallback_attempts = int(state.get("file_content_fallback_attempts", 0))
        if attempted and fallback_attempts < 1:
            state["file_content_fallback_attempts"] = fallback_attempts + 1
            if plain:
                ctx.messages.append({"role": "assistant", "content": plain[:8000]})
            ctx.messages.append({
                "role": "system",
                "content": (
                    "A chamada create_file anterior veio inválida e não foi executada. "
                    "Agora NÃO emita JSON nem chamada de ferramenta. Escreva somente o conteúdo "
                    "completo que deve entrar no arquivo, em português, com título e conteúdo útil. "
                    "Não inclua cercas Markdown, comentários sobre ferramentas, nem diga que salvou. "
                    "O backend criará o arquivo depois de receber este texto."
                ),
            })
            await ctx.persist_job("running")
            return AgentNoToolCallResult(continue_loop=True)
        if plain and not attempted and len(plain) >= 160:
            plain = re.sub(r"^\s*```[a-zA-Z0-9_-]*\s*|\s*```$", "", plain).strip()
            requested = re.search(
                r"([A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:txt|md|csv|json|html|xml|py|js|css|ya?ml|sql|log|pdf|docx|xlsx|pptx))",
                ctx.task, re.IGNORECASE,
            )
            extension = re.search(
                r"\b(txt|md|csv|json|html|xml|py|js|css|yaml|yml|sql|log|pdf|docx|xlsx|pptx)\b",
                ctx.task, re.IGNORECASE,
            )
            name = requested.group(1) if requested else "resumo-ada-m." + (extension.group(1).lower() if extension else "txt")
            ctx.publish_progress({
                "event": "progress", "phase": "agent_step_start",
                "tool": "create_file", "label": "Criar arquivo: " + name,
                "status": "Salvando o conteúdo produzido…",
            })
            try:
                metadata = await asyncio.to_thread(
                    ctx.create_generated_file, ctx.session_id, name, plain
                )
                ctx.generated_files.append(metadata)
                ctx.publish_generated_file(metadata)
                ctx.publish_progress({
                    "event": "progress", "phase": "agent_step_result",
                    "tool": "create_file", "ok": True,
                    "status": "Arquivo criado e confirmado pelo armazenamento.",
                })
                ctx.events.append({
                    "step": int(state.get("step_count", 0)) + 1,
                    "tool": "create_file", "ok": True,
                    "file_name": metadata.get("file_name", name),
                    "file_id": metadata.get("id"),
                    "execution": "plain_text_fallback",
                })
                state["step_count"] = int(state.get("step_count", 0)) + 1
                ctx.set_step_count(state["step_count"])
                ctx.data["generated_files"] = ctx.generated_files
                ctx.messages.append({
                    "role": "assistant",
                    "content": f"Arquivo {metadata.get('file_name', name)} criado e salvo.",
                })
                await ctx.persist_job("completed")
                return AgentNoToolCallResult(
                    False,
                    f"✅ Arquivo **{metadata.get('file_name', name)}** criado com sucesso. "
                    "O link de download está logo abaixo desta resposta.",
                    ctx.data,
                )
            except Exception as exc:
                ctx.publish_progress({
                    "event": "progress", "phase": "agent_step_result",
                    "tool": "create_file", "ok": False,
                    "status": "Falhou — o armazenamento não confirmou a criação.",
                })
                print(f"[create_file] text fallback failed ({type(exc).__name__}): {str(exc)[:240]}")
                if not isinstance(exc, (ValueError, TypeError)):
                    ctx.state["pending_tool"] = {"name": "create_file", "args": {"name": name}}
                    reason = "A gravação do arquivo teve resultado incerto; confira se ele foi salvo antes de repetir."
                    ctx.set_pause_reason(reason)
                    await ctx.persist_job("paused")
                    return AgentNoToolCallResult(
                        False,
                        "⚠️ O armazenamento não confirmou a gravação. O arquivo pode ter sido salvo; "
                        "verifique a lista de arquivos antes de autorizar uma nova tentativa. A tarefa foi pausada.",
                        ctx.data,
                    )
                return AgentNoToolCallResult(
                    False,
                    "❌ O conteúdo não passou pela validação de armazenamento. Nenhum link foi apresentado.",
                    ctx.data,
                )

    must_recover = attempted or (ctx.terminal_required and ctx.terminal_calls_this_run == 0)
    if must_recover:
        retries = int(state.get("malformed_tool_retries", 0))
        if retries < ctx.recovery_max_attempts:
            state["malformed_tool_retries"] = retries + 1
            if content:
                ctx.messages.append({
                    "role": "assistant",
                    "content": "A resposta anterior foi rejeitada pelo validador de chamadas; nenhuma ferramenta foi executada.",
                })
            if file_task and not attempted:
                instruction = (
                    "A tentativa anterior de criação de arquivo veio incompleta ou inválida. "
                    "NENHUMA ferramenta foi executada. Gere uma chamada NOVA e completa, "
                    "respondendo APENAS com JSON válido em uma linha, exatamente neste formato: "
                    '{"tool":"create_file","args":{"name":"nome_solicitado.ext","content":"conteúdo completo do arquivo"}}. '
                    "O objeto args deve conter obrigatoriamente name (nome com extensão) e content "
                    "(todo o conteúdo textual). Não use filename, text, markdown ao redor, comentários "
                    "ou texto antes/depois do JSON. Para PDF, use texto simples com títulos Markdown. "
                    "Não tente usar terminal para criar esse arquivo."
                )
            else:
                instruction = (
                    "A chamada anterior estava incompleta ou inválida; nenhuma ferramenta foi executada. "
                    "Corrija somente a chamada que você tentou fazer, mantendo a mesma ferramenta e a intenção "
                    "do pedido original. Não troque para terminal, não crie arquivos e não inicie outra ação. "
                    "Responda apenas com uma chamada JSON válida."
                )
            ctx.messages.append({"role": "system", "content": instruction})
            await ctx.persist_job("running")
            return AgentNoToolCallResult(continue_loop=True)
        if ctx.job_id:
            ctx.messages.append({
                "role": "assistant",
                "content": "Não consegui obter uma chamada de ferramenta completa e válida. Nenhuma chamada incompleta foi executada.",
            })
            state["pause_reason"] = "Chamada de ferramenta inválida; checkpoint preservado."
            ctx.set_pause_reason(state["pause_reason"])
            await ctx.persist_job("paused")
        return AgentNoToolCallResult(
            False,
            f"❌ Não consegui obter uma chamada de ferramenta completa e válida após {ctx.recovery_max_attempts} tentativas de recuperação. "
            "Nenhuma chamada incompleta foi executada. O checkpoint foi preservado quando disponível; "
            "envie 'continuar' para tentar retomar.",
            ctx.data,
        )

    ctx.messages.append({"role": "assistant", "content": content.strip()})
    if ctx.job_id:
        await ctx.persist_job("completed")
    return AgentNoToolCallResult(False, content.strip(), ctx.data)
