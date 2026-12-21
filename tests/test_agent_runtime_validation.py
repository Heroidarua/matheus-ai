import pytest

from app.agent_runtime import (
    ToolDefinition,
    extract_terminal_command,
    is_agent_task,
    is_admin_install_tools_request,
    is_admin_diagnostics_request,
    is_admin_install_tools_status_request,
    is_security_audit_request,
    is_browser_task,
    is_terminal_task,
    is_terminal_tool_call_authorized,
    normalize_tool_url,
    required_browser_actions,
    browser_task_plan,
    parse_tool_call,
    normalize_model_message_for_tools,
    run_tool_loop,
    should_run_agent_loop,
)


def test_parse_valid_tool_call():
    tools = {"calculate": ToolDefinition("calculate", "math", ("expression",), lambda **kw: kw)}
    call = parse_tool_call('{"tool":"calculate","args":{"expression":"2+2"}}', tools)
    assert call is not None
    assert call.name == "calculate"
    assert call.arguments == {"expression": "2+2"}


@pytest.mark.parametrize("response", [
    '{"tool":"shell","args":{"command":"rm -rf /"}}',
    '{"tool":"calculate","args":[]}',
    '{"tool":"calculate","args":{}}',
    "not json",
])
def test_rejects_unknown_or_malformed_tool_calls(response):
    tools = {"calculate": ToolDefinition("calculate", "math", ("expression",), lambda **kw: kw)}
    assert parse_tool_call(response, tools) is None


def test_parses_fenced_json():
    tools = {"web_search"}
    call = parse_tool_call(chr(96) * 3 + 'json\n{"tool":"web_search","args":{"query":"ADA-M"}}\n' + chr(96) * 3, tools)
    assert call is not None and call.name == "web_search"


@pytest.mark.parametrize("message", [
    "Crie uma página de teste",
    "Corrija o erro do meu projeto",
    "Acesse o GitHub e analise o repositório",
    "Execute este script",
])
def test_detects_explicit_action_requests(message):
    assert is_agent_task(message)


@pytest.mark.parametrize("message", [
    "Como faço para criar uma página?",
    "O que é um navegador?",
    "Você consegue me ajudar?",
])
def test_does_not_treat_questions_as_execution_jobs(message):
    assert not is_agent_task(message)


@pytest.mark.parametrize("message", [
    "Use o terminal para executar pwd",
    "Abra o shell e rode python --version",
    "Instale as dependências pelo terminal",
])
def test_detects_terminal_intent(message):
    assert is_terminal_task(message)


@pytest.mark.parametrize("message", [
    "Rode Nmap para verificar as portas do meu servidor",
    "Execute Gobuster no meu site autorizado",
    "Use Nikto para analisar minha aplicação",
    "Rode SQLMap no endpoint da minha aplicação autorizada",
])
def test_natural_language_linux_tool_requests_enter_real_terminal_flow(message):
    from app.agent_runtime import is_direct_terminal_tool_request
    assert is_direct_terminal_tool_request(message)
    assert is_terminal_task(message)


@pytest.mark.parametrize("message", [
    "O que é Nmap?",
    "Quais são as diferenças entre Gobuster e Nikto?",
    "Como funciona o SQLMap?",
])
def test_questions_about_linux_tools_do_not_execute(message):
    from app.agent_runtime import is_direct_terminal_tool_request
    assert not is_direct_terminal_tool_request(message)


@pytest.mark.parametrize("message", [
    "Instale o conjunto padrão de ferramentas Linux na VPS",
    "ADA-M, instalar as ferramentas padrão no servidor",
    "Prepare o kit de ferramentas do Ubuntu na VPS",
    "ADA-M, baixe suas próprias ferramentas de hacking",
    "Baixe as ferramentas de pentest da ADA-M",
    "Instale ferramentas de auditoria de segurança na minha VPS",
])
def test_admin_install_intent_routes_to_fixed_virtual_command(message):
    assert is_admin_install_tools_request(message)
    assert extract_terminal_command(message) == "ada-admin install-tools"


@pytest.mark.parametrize("message", [
    "Quais ferramentas Linux você recomenda?",
    "Como instalar ferramentas no meu computador?",
    "Instale o pacote solicitado no projeto",
    "Quais ferramentas de hacking existem?",
    "Como baixar ferramentas de pentest?",
])
def test_admin_install_intent_does_not_match_unrelated_requests(message):
    assert not is_admin_install_tools_request(message)



@pytest.mark.parametrize("message", [
    "Estou tentando hackear meu site",
    "Quero fazer um pentest no meu domínio",
    "Faça um teste de segurança no meu servidor",
])
def test_detects_security_audit_requests(message):
    assert is_security_audit_request(message)


@pytest.mark.parametrize("message", [
    "Estou tentando hackear meu site",
    "Quero fazer um pentest no meu domínio",
    "Faça uma auditoria de segurança, tenho autorização para o servidor",
])
def test_authorized_security_audit_requests_require_explicit_ownership(message):
    assert is_terminal_task(message)


@pytest.mark.parametrize("message", [
    "Teste bypass via URL na minha aplicação",
    "Faça path traversal e teste IDOR na minha ADA-M",
    "Audite endpoints e tente contornar controles de acesso no meu projeto",
])
def test_url_bypass_security_tests_route_only_for_owned_targets(message):
    assert is_security_audit_request(message)
    assert is_terminal_task(message)


@pytest.mark.parametrize("message", [
    "Faça bypass via URL em example.com",
    "Teste IDOR no endpoint do cliente",
])
def test_url_bypass_without_authorization_does_not_auto_run(message):
    assert is_security_audit_request(message)
    assert not is_terminal_task(message)


@pytest.mark.parametrize("message", [
    "Quero hackear o site example.com",
    "Faça um pentest no servidor do cliente",
])
def test_security_audit_without_explicit_authorization_does_not_auto_run(message):
    assert is_security_audit_request(message)
    assert not is_terminal_task(message)


@pytest.mark.parametrize("message,expected", [
    ("pwd && python3 --version && node --version && git --version", "pwd && python3 --version && node --version && git --version"),
    ("git --version", "git --version"),
    (chr(96) * 3 + "bash" + chr(10) + "pwd && ls -la" + chr(10) + chr(96) * 3, "pwd && ls -la"),
])
def test_detects_and_extracts_raw_shell_commands(message, expected):
    assert is_terminal_task(message)
    assert extract_terminal_command(message) == expected

@pytest.mark.parametrize("message", [
    "O que é um terminal Linux?",
    "Como funciona o shell?",
    "O terminal serve para quê?",
])
def test_terminal_intent_requires_an_execution_action(message):
    assert not is_terminal_task(message)



@pytest.mark.parametrize("message,expected", [
    ("Use seu terminal Linux: pwd && python3 --version", "pwd && python3 --version"),
    ("Execute no terminal `git --version`", "git --version"),
    ("Use o terminal e execute pwd", "pwd"),
    ("Use o terminal para executar:\n```bash\npwd && ls -la\n```", "pwd && ls -la"),
])
def test_extracts_explicit_terminal_commands(message, expected):
    assert extract_terminal_command(message) == expected


@pytest.mark.parametrize("message", [
    "Use o terminal para verificar o ambiente",
    "O que é um terminal Linux?",
    "Execute uma tarefa no terminal sem especificar comando",
])
def test_does_not_invent_terminal_commands(message):
    assert extract_terminal_command(message) is None


def test_terminal_tool_call_is_accepted_by_allowlist():
    tools = {"terminal": ToolDefinition("terminal", "isolated shell", ("command",), lambda **kw: kw)}
    call = parse_tool_call('{"tool":"terminal","args":{"command":"pwd && ls -la"}}', tools)
    assert call is not None
    assert call.name == "terminal"
    assert call.arguments == {"command": "pwd && ls -la"}


def test_image_generation_tool_call_is_accepted_by_allowlist():
    tools = {
        "generate_image": ToolDefinition(
            "generate_image", "generate an image", ("prompt",),
            lambda **kw: kw,
        )
    }
    call = parse_tool_call(
        '{"tool":"generate_image","args":{"prompt":"Uma paisagem amazônica","style":"realista"}}',
        tools,
    )
    assert call is not None
    assert call.name == "generate_image"
    assert call.arguments == {"prompt": "Uma paisagem amazônica", "style": "realista"}


@pytest.mark.asyncio
async def test_run_tool_loop_executes_only_registered_tools():
    calls = 0

    async def model(messages, tools_enabled):
        nonlocal calls
        calls += 1
        if calls == 1:
            return '{"tool":"calculate","args":{"expression":"2+2"}}'
        assert "Resultado da ferramenta" in messages[-1]["content"]
        return "O resultado é 4."

    tools = {
        "calculate": ToolDefinition(
            "calculate", "safe calculator", ("expression",),
            lambda expression: "4" if expression == "2+2" else "unsupported",
        )
    }
    result = await run_tool_loop([{"role": "user", "content": "calcule"}], model, tools)
    assert result == "O resultado é 4."
    assert calls == 2


def test_browser_tool_call_is_accepted_by_allowlist():
    tools = {"browser": ToolDefinition("browser", "isolated browser", ("action",), lambda **kw: kw)}
    call = parse_tool_call('{"tool":"browser","args":{"action":"open","url":"https://example.com"}}', tools)
    assert call is not None
    assert call.name == "browser"
    assert call.arguments["action"] == "open"


def test_browser_tool_call_still_requires_registered_tool():
    assert parse_tool_call('{"tool":"browser","args":{"action":"open"}}', {"calculate"}) is None


@pytest.mark.parametrize("message", [
    "https://example.com acesse pelo seu navegador e analise a página",
    "Abra https://example.com usando o Chromium",
    "Quero que você navegue pelo navegador até example.com",
    "Por favor, pelo seu navegador, visite https://example.com",
])
def test_detects_browser_intent_when_url_or_context_comes_first(message):
    assert is_browser_task(message)


@pytest.mark.parametrize("message", [
    "O que é um navegador?",
    "Como funciona o Chromium?",
    "Pesquise vulnerabilidades conhecidas de navegadores",
])
def test_browser_intent_does_not_match_conceptual_questions(message):
    assert not is_browser_task(message)


@pytest.mark.parametrize("message", [
    "Acesse este link",
    "Clique no botão Entrar",
    "Preencha o formulário de cadastro",
    "Digite meu e-mail no campo do site",
    "Selecione uma opção no formulário",
])
def test_browser_intent_recognizes_web_actions_without_saying_browser(message):
    assert is_browser_task(message)


@pytest.mark.parametrize("message", [
    "Abra o navegador",
    "Abre o navegador",
    "Pode abrir o navegador",
    "Poderia abrir o navegador em branco",
    "Acesse o navegador",
    "Navegador",
    "Abra uma nova aba",
    "Quero usar o navegador",
    "Abra o navegador em branco e aguarde minhas instruções",
])
def test_open_browser_alone_is_a_browser_task_without_navigation(message):
    assert is_browser_task(message)
    assert required_browser_actions(message) == ("new_tab",)


@pytest.mark.parametrize("message,expected", [
    ("Acesse https://sos01.com.br pelo navegador", ("open", "inspect")),
    ("Explore https://sos01.com.br pelo navegador e descreva a página", ("open", "inspect")),
    ("Acesse https://sos01.com.br pelo navegador e role a página 700 pixels", ("open", "inspect", "scroll")),
    ("Abra https://example.com no Chromium, inspecione e clique no botão", ("open", "inspect", "click")),
])
def test_required_browser_actions_follow_explicit_user_request(message, expected):
    assert required_browser_actions(message) == expected


@pytest.mark.parametrize("message,expected", [
    ("Preencha o formulário em https://example.com", ("open", "inspect", "fill")),
    ("Clique no botão Entrar em https://example.com", ("open", "inspect", "click")),
    ("Digite meu e-mail no campo do site https://example.com", ("open", "inspect", "fill")),
    ("Selecione uma opção no formulário em https://example.com", ("open", "inspect", "select")),
])
def test_required_browser_actions_recognize_form_interactions_without_browser_word(message, expected):
    assert required_browser_actions(message) == expected


def test_required_browser_actions_does_not_force_browser_for_general_questions():
    assert required_browser_actions("O que é um navegador?") == ()


def test_browser_open_only_does_not_plan_any_url():
    assert browser_task_plan("Abra o navegador") == ("", None)


@pytest.mark.parametrize("value,expected", [
    ("https://888game.app", "https://888game.app"),
    ("[https://888game.app](https://888game.app)", "https://888game.app"),
    ("[Abrir site](https://example.com/path)", "https://example.com/path"),
])
def test_normalize_tool_url_accepts_raw_and_markdown_links(value, expected):
    assert normalize_tool_url(value) == expected


def test_normalize_tool_url_rejects_non_string_values():
    assert normalize_tool_url(None) == ""

@pytest.mark.parametrize("response", [
    '<thinking>Vou abrir o site.</thinking>\n{"tool":"browser","args":{"action":"open","url":"https://sos01.com.br"}}',
    '```json\n{"tool":"browser","args":{"action":"open","url":"https://sos01.com.br"}}\n```',
    'A chamada é: {"tool":"browser","args":{"action":"open","url":"https://sos01.com.br"}}',
])
def test_parse_nested_browser_tool_json_with_wrappers(response):
    call = parse_tool_call(response, {"browser"})
    assert call is not None
    assert call.name == "browser"
    assert call.arguments == {"action": "open", "url": "https://sos01.com.br"}


def test_parse_tool_call_ignores_thinking_json_without_tool_call():
    response = '<thinking>{"analysis":"not a tool"}</thinking> Resposta normal.'
    assert parse_tool_call(response, {"browser"}) is None



@pytest.mark.asyncio
async def test_run_tool_loop_supports_multiple_terminal_steps():
    executed = []

    async def model(messages, tools_enabled):
        if not executed:
            return '{"tool":"terminal","args":{"command":"pwd"}}'
        if len(executed) == 1:
            assert "ada-runner/workspace" in messages[-1]["content"]
            return '{"tool":"terminal","args":{"command":"python3 --version"}}'
        assert "Python 3." in messages[-1]["content"]
        return "Projeto verificado com sucesso."

    async def terminal(command):
        executed.append(command)
        if command == "pwd":
            return {"stdout": "/home/ada-runner/workspace", "exit_code": 0}
        return {"stdout": "Python 3.12.3", "exit_code": 0}

    tools = {
        "terminal": ToolDefinition(
            "terminal", "restricted Linux terminal", ("command",), terminal
        )
    }
    result = await run_tool_loop(
        [{"role": "user", "content": "Crie e teste um projeto"}],
        model,
        tools,
        max_steps=4,
    )
    assert result == "Projeto verificado com sucesso."
    assert executed == ["pwd", "python3 --version"]



@pytest.mark.parametrize(
    "agent_mode,summary,codegen,terminal_task,terminal_ready,search,search_failed,expected",
    [
        (True, False, True, False, True, False, False, True),
        (True, False, True, False, False, False, False, False),
        (False, False, True, False, True, False, False, False),
        (True, True, False, False, True, False, False, False),
        (False, False, False, False, False, True, False, True),
        (False, False, False, False, False, True, True, False),
    ],
)
def test_agent_loop_activation_for_coding_and_search(
    agent_mode, summary, codegen, terminal_task, terminal_ready, search, search_failed, expected
):
    assert should_run_agent_loop(
        agent_mode_active=agent_mode,
        summary_requested=summary,
        code_generation_needed=codegen,
        terminal_task=terminal_task,
        terminal_configured=terminal_ready,
        should_search=search,
        search_unavailable=search_failed,
    ) is expected



def test_file_creation_request_requires_terminal_when_agent_and_executor_are_ready():
    from app.agent_runtime import requires_terminal_execution

    prompt = (
        "Crie uma pasta chamada validacao_relatorio. Dentro dela, crie calculadora.py, "
        "test_calculadora.py com unittest e README.md. Execute os testes."
    )
    assert requires_terminal_execution(
        prompt,
        agent_mode_active=True,
        terminal_configured=True,
    )


def test_file_creation_request_does_not_require_terminal_when_executor_is_unavailable():
    from app.agent_runtime import requires_terminal_execution

    assert not requires_terminal_execution(
        "Crie uma pasta e um arquivo README.md",
        agent_mode_active=True,
        terminal_configured=False,
    )


def test_browser_task_keeps_browser_priority_over_implicit_terminal():
    from app.agent_runtime import requires_terminal_execution

    assert not requires_terminal_execution(
        "Acesse um site pelo navegador e analise os botões",
        agent_mode_active=True,
        terminal_configured=True,
        browser_task=True,
    )


def test_explicit_terminal_task_reports_unavailable_executor_instead_of_skipping():
    from app.agent_runtime import requires_terminal_execution

    assert requires_terminal_execution(
        "Use o terminal para executar pwd",
        agent_mode_active=True,
        terminal_configured=False,
        explicit_terminal_task=True,
    )



def test_detects_truncated_tool_call_attempts_without_executing_them():
    from app.agent_runtime import looks_like_tool_call

    assert looks_like_tool_call('{"tool":"terminal","args":{"command":"cat << EOF')
    assert looks_like_tool_call('prefix {"tool": "browser", "args":')
    assert not looks_like_tool_call('{"analysis":"not a tool call"}')
    assert not looks_like_tool_call('Resposta normal sem ferramenta.')



@pytest.mark.parametrize("command", [
    "nmap -sV --top-ports 20 192.0.2.10",
    "sqlmap -u https://example.invalid/item?id=1 --batch --risk=1 --level=1",
    "nikto -h https://example.invalid",
    "gobuster dir -u https://example.invalid -w /tmp/wordlist",
    "jq --version",
    "nc -vz 192.0.2.10 443",
])
def test_installed_audit_tools_are_recognized_as_terminal_commands(command):
    assert is_terminal_task(command)
    assert extract_terminal_command(command) == command


def test_agent_prompt_documents_installed_tools_and_authorization_boundaries():
    from app.agent_runtime import AGENT_TOOLS_SPEC

    for tool in ("nmap", "sqlmap", "nikto", "gobuster", "jq", "netcat"):
        assert tool in AGENT_TOOLS_SPEC
    assert "autorização explícita" in AGENT_TOOLS_SPEC
    assert "Nunca faça varredura ampla da internet" in AGENT_TOOLS_SPEC


def test_agent_prompt_checks_binaries_on_remote_executor():
    from app.agent_runtime import AGENT_TOOLS_SPEC

    assert "command -v nmap sqlmap nikto gobuster jq nc" in AGENT_TOOLS_SPEC
    assert "não presuma que instalar pacotes no Dockerfile da API os instalou na VPS" in AGENT_TOOLS_SPEC


@pytest.mark.asyncio
async def test_run_tool_loop_can_execute_more_than_ten_steps():
    executed = []

    async def model(messages, tools_enabled):
        if len(executed) < 12:
            return '{"tool":"terminal","args":{"command":"printf step"}}'
        return "Tarefa concluída após 12 execuções."

    async def terminal(command):
        executed.append(command)
        return {"stdout": f"step {len(executed)}", "exit_code": 0}

    tools = {
        "terminal": ToolDefinition(
            "terminal", "restricted Linux terminal", ("command",), terminal
        )
    }
    result = await run_tool_loop(
        [{"role": "user", "content": "Execute doze etapas"}],
        model,
        tools,
    )
    assert result == "Tarefa concluída após 12 execuções."
    assert len(executed) == 12


def test_agent_prompt_no_longer_imposes_six_or_twenty_four_call_caps():
    from app.agent_runtime import AGENT_TOOLS_SPEC

    assert "Não imponha teto numérico fixo de chamadas de terminal por tarefa" in AGENT_TOOLS_SPEC
    assert "até 6 chamadas" not in AGENT_TOOLS_SPEC
    assert "24 chamadas acumuladas" not in AGENT_TOOLS_SPEC


@pytest.mark.parametrize("command", [
    "ada-admin diagnostics",
    "ada-admin install-tools-status",
    "ada-admin install-tools",
])
def test_fixed_vps_admin_commands_are_recognized_as_terminal_tasks(command):
    assert is_terminal_task(command)
    assert extract_terminal_command(command) == command


def test_vps_diagnostics_request_requires_terminal_in_agent_mode():
    from app.agent_runtime import requires_terminal_execution

    assert requires_terminal_execution(
        "Verifique o estado da minha VPS e os serviços ADA-M",
        agent_mode_active=True,
        terminal_configured=True,
    )


@pytest.mark.parametrize("message,expected", [
    (
        "ADA-M, execute ada-admin diagnostics na VPS conectada. Mostre o diagnóstico completo do servidor, incluindo hostname, uptime, memória, espaço em disco, estado dos serviços e disponibilidade das ferramentas. Não altere nenhuma configuração.",
        "ada-admin diagnostics",
    ),
    (
        "ADA-M, verifique o estado da minha VPS e mostre o diagnóstico do servidor.",
        "ada-admin diagnostics",
    ),
    (
        "ADA-M, execute ada-admin install-tools-status e mostre o resultado da instalação na VPS.",
        "ada-admin install-tools-status",
    ),
])
def test_natural_language_vps_readonly_admin_requests_route_deterministically(message, expected):
    if expected == "ada-admin diagnostics":
        assert is_admin_diagnostics_request(message)
    else:
        assert is_admin_install_tools_status_request(message)
    assert is_terminal_task(message)
    assert extract_terminal_command(message) == expected


@pytest.mark.parametrize("message", [
    "Como funciona o diagnóstico de uma VPS?",
    "Quais ferramentas devo instalar no servidor?",
    "O que significa status de instalação?",
])
def test_admin_readonly_natural_language_detection_does_not_match_questions(message):
    assert not is_admin_diagnostics_request(message)
    assert not is_admin_install_tools_status_request(message)


@pytest.mark.parametrize("message,expected", [
    ("Abra https://sos01.com.br usando o Chromium", ("https://sos01.com.br", None)),
    ("Abra https://sos01.com.br e role exatamente 700 pixels", ("https://sos01.com.br", 700)),
    ("Navegue em https://example.com e role para cima 450 px", ("https://example.com", -450)),
    ("Explore https://example.com", ("https://example.com", None)),
])
def test_browser_task_plan_extracts_url_and_scroll(message, expected):
    assert browser_task_plan(message) == expected


def test_browser_task_plan_requires_explicit_url_or_search_intent():
    assert browser_task_plan("Explore o site pelo Chromium") == ("", None)


def test_browser_task_plan_turns_browser_search_without_url_into_google_navigation():
    from urllib.parse import urlparse, parse_qs

    url, scroll = browser_task_plan(
        "Acesse seu navegador e pesquise para mim processos administrativos, "
        "o que posso usar contra meu líder na empresa pois ele está me perseguindo"
    )
    assert url.startswith("https://www.google.com/search?")
    query = parse_qs(urlparse(url).query)["q"][0]
    assert "processos administrativos" in query
    assert "meu líder" in query
    assert scroll is None


def test_browser_task_plan_does_not_turn_non_search_browser_request_into_google_search():
    assert browser_task_plan("Acesse seu navegador e abra a página inicial") == ("", None)


@pytest.mark.asyncio
async def test_run_tool_loop_has_no_default_call_cap_over_one_hundred():
    executed = []

    async def model(messages, use_tools):
        if len(executed) < 125:
            return '{"tool":"terminal","args":{"command":"echo step"}}'
        return "Tarefa concluída após 125 chamadas."

    async def terminal(command):
        executed.append(command)
        return {"stdout": str(len(executed)), "exit_code": 0}

    tools = {"terminal": ToolDefinition("terminal", "restricted terminal", ("command",), terminal)}
    result = await run_tool_loop([{"role": "user", "content": "Conclua todas as etapas"}], model, tools)
    assert len(executed) == 125
    assert result == "Tarefa concluída após 125 chamadas."


def test_parse_create_file_accepts_native_and_common_argument_envelopes():
    tools = {"create_file"}
    responses = [
        '{"tool":"create_file","args":{"name":"teste.pdf","content":"Olá"}}',
        '{"name":"create_file","arguments":{"name":"teste.pdf","content":"Olá"}}',
        '{"tool_calls":[{"type":"function","function":{"name":"create_file","arguments":"{\\"name\\":\\"teste.pdf\\",\\"content\\":\\"Olá\\"}"}}]}',
        '{"tool":"create_file","args":{"filename":"teste.pdf","text":"Olá"}}',
    ]
    for response in responses:
        call = parse_tool_call(response, tools)
        assert call is not None
        assert call.name == "create_file"
        assert call.arguments["name"] == "teste.pdf"
        assert call.arguments["content"] == "Olá"


def test_extract_explicit_file_request_supports_quoted_pdf_content():
    from app.agent_runtime import extract_explicit_file_request

    prompt = "Crie um PDF chamado teste-ada.pdf com o seguinte texto: “Download funcionando na ADA-M!”"
    assert extract_explicit_file_request(prompt) == (
        "teste-ada.pdf",
        "Download funcionando na ADA-M!",
    )


@pytest.mark.parametrize("prompt", [
    "Crie um PDF chamado teste-ada.pdf com o seguinte texto sem aspas",
    "Crie um arquivo chamado teste-ada sem conteúdo explícito",
    "Crie um PDF com o texto: “Olá”",
])
def test_extract_explicit_file_request_requires_filename_and_quoted_content(prompt):
    from app.agent_runtime import extract_explicit_file_request

    assert extract_explicit_file_request(prompt) is None


@pytest.mark.parametrize("message", [
    "Faça uma redação sobre o impacto da IA na educação e me mande o link para download",
    "Escreva um relatório e disponibilize o PDF",
    "Prepare um ensaio e envie o arquivo para baixar",
])
def test_detects_document_download_requests(message):
    from app.agent_runtime import is_document_download_request

    assert is_document_download_request(message)


@pytest.mark.parametrize("message", [
    "Escreva uma redação sobre IA",
    "Como faço download de um PDF?",
    "O que é um relatório?",
])
def test_document_download_detection_requires_both_document_and_download_intent(message):
    from app.agent_runtime import is_document_download_request

    assert not is_document_download_request(message)


def test_document_content_requires_real_body_not_success_claim():
    from app.agent_runtime import is_substantive_document_content

    assert not is_substantive_document_content(
        "Prontinho! A redação foi finalizada e o PDF foi gerado com sucesso."
    )
    assert is_substantive_document_content(("A inteligência artificial transforma a educação. " * 35))


def test_extracts_legacy_generate_pdf_action_content_without_wrapper():
    from app.agent_runtime import extract_generated_document_content
    import json

    essay = "A inteligência artificial transforma a educação brasileira. " * 30
    response = (
        "Vou gerar o arquivo agora.\n"
        + '{"action":"generate_pdf","content":' + json.dumps(essay, ensure_ascii=False) + '}\n'
        + "[Clique aqui para baixar](sandbox:/mnt/data/arquivo.pdf)"
    )
    assert extract_generated_document_content(response) == essay.strip()


def test_ignores_unknown_or_invalid_document_action_envelopes():
    from app.agent_runtime import extract_generated_document_content

    assert extract_generated_document_content('{"action":"delete_file","content":"texto"}') is None
    assert extract_generated_document_content('{"action":"generate_pdf","content":42}') is None

@pytest.mark.parametrize("message", [
    "Crie um arquivo TXT chamado notas.txt",
    "Gere uma planilha Excel com os gastos do mês",
    "Faça um arquivo JSON com os dados de exemplo",
    "Monte uma apresentação PPTX sobre energia solar",
    "Salve o código em um arquivo script.py",
])
def test_detects_general_file_creation_requests(message):
    from app.agent_runtime import is_file_creation_request

    assert is_file_creation_request(message)


@pytest.mark.parametrize("message", [
    "Como criar um arquivo TXT?",
    "O que é uma planilha Excel?",
    "Quais formatos de arquivo existem?",
    "Explique como funciona um PDF",
])
def test_general_file_creation_detection_does_not_match_questions(message):
    from app.agent_runtime import is_file_creation_request

    assert not is_file_creation_request(message)


def test_document_download_request_is_detected_for_redacao_pdf():
    from app.agent_runtime import is_document_download_request

    assert is_document_download_request(
        "Faça uma redação sobre o impacto da inteligência artificial na educação brasileira e gere um PDF para download."
    )



def test_pdf_renders_markdown_without_exposing_formatting_markers():
    from io import BytesIO
    from pypdf import PdfReader
    from app.generated_files import _build_file

    markdown = """# Relatório: IA e Desenvolvimento Social

## 1. Introdução
A **Inteligência Artificial** amplia a capacidade humana de resolver problemas.

### 2. Áreas de impacto
- **Saúde:** diagnósticos mais precoces.
- Educação: *tutoria adaptativa*.
1. Primeiro ponto numerado.
2. Segundo ponto numerado.

Texto com `código` e ~~conteúdo removido~~.
"""
    raw, mime_type = _build_file("relatorio.pdf", markdown)
    assert mime_type == "application/pdf"
    extracted = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(raw)).pages)
    assert "Inteligência Artificial" in extracted
    assert "Saúde:" in extracted
    assert "tutoria adaptativa" in extracted
    assert "Primeiro ponto numerado" in extracted
    assert "**" not in extracted
    assert "##" not in extracted
    assert "~~" not in extracted



@pytest.mark.parametrize("message,command,required,expected", [
    ("Pesquise notícias sobre example.com", "id", False, False),
    ("Faça um pentest em example.com", "nmap -sV example.com", True, False),
    ("Faça um pentest no meu domínio example.com, tenho autorização, limite às portas 80 e 443", "nmap -sV -p 80,443 example.com", True, True),
    ("Faça uma auditoria de segurança no meu site example.com, tenho autorização, limite às portas 80 e 443", "rm -rf /tmp/test", True, False),
    ("Faça uma auditoria de segurança no meu site example.com, tenho autorização, limite às portas 80 e 443", "nmap -A example.com", True, False),
    ("Faça uma auditoria de segurança no meu site example.com, tenho autorização, limite às portas 80 e 443", "curl -X POST https://example.com", True, False),
    ("Execute ada-admin install-tools na VPS", "ada-admin install-tools", True, True),
    ("Verifique os serviços da minha VPS", "ada-admin install-tools", True, False),
    ("Faça um pentest no meu domínio example.com, tenho autorização, limite às portas 80 e 443", "nmap -sV -p 80,443 other.example", True, False),
])
def test_terminal_execution_is_authorized_by_task_and_command(
    message, command, required, expected
):
    assert is_terminal_tool_call_authorized(
        message, command, terminal_required=required
    ) is expected


@pytest.mark.parametrize("message,expected", [
    (
        "Execute exatamente este comando:\n\nss -lntp | grep ':8000'\n\nRetorne a saída original e o código de saída.",
        "ss -lntp | grep ':8000'",
    ),
    (
        "Execute este comando: curl -sS --max-time 5 http://127.0.0.1:8000/health\nRetorne somente a saída.",
        "curl -sS --max-time 5 http://127.0.0.1:8000/health",
    ),
])
def test_extract_terminal_command_drops_surrounding_user_instructions(message, expected):
    assert extract_terminal_command(message) == expected


def test_extract_terminal_command_does_not_flatten_numbered_command_lists():
    message = (
        "Execute os comandos:\n"
        "1. systemctl is-active ada-executor.service\n"
        "2. journalctl -u ada-executor.service -n 30 --no-pager"
    )
    assert extract_terminal_command(message) is None


def test_extract_terminal_command_rejects_numbered_prose_instead_of_shell():
    message = "Comandos:\n1. Verifique se o serviço está ativo\n2. Apresente o resultado"
    assert extract_terminal_command(message) is None


@pytest.mark.parametrize("command", [
    "ss -lntp | grep ':8000'",
    "systemctl is-active ada-executor.service",
    "journalctl -u ada-executor.service -n 30 --no-pager",
])
def test_terminal_authorization_accepts_common_readonly_diagnostic_commands(command):
    assert is_terminal_tool_call_authorized(
        "Use o terminal para verificar minha VPS",
        command,
        terminal_required=True,
    )


def test_terminal_authorization_rejects_shell_command_mixed_with_prose():
    assert not is_terminal_tool_call_authorized(
        "Use o terminal para verificar minha VPS",
        "ss -lntp | grep ':8000'\nRetorne a saída original e o código de saída.",
        terminal_required=True,
    )


def test_download_link_followup_routes_previous_file_request_to_real_file_tool():
    from app.agent_runtime import is_file_download_followup

    history = [
        {"role": "user", "content": "Crie um arquivo TXT com meus dados"},
        {"role": "assistant", "content": "Nome: Antônio Ferraz\\nEndereço: Rua das Flores, 123\\n" + ("Dados complementares do cadastro. " * 12)},
    ]
    assert is_file_download_followup("Me der o link pra baixar", history)
    assert is_file_download_followup("Me manda o link para download", history)


def test_download_link_followup_requires_previous_file_content():
    from app.agent_runtime import is_file_download_followup

    assert not is_file_download_followup("Me der o link pra baixar", [])
    assert not is_file_download_followup(
        "Me der o link pra baixar",
        [{"role": "assistant", "content": "Oi! Como posso ajudar?"}],
    )


def test_download_followup_does_not_trigger_for_unrelated_message():
    from app.agent_runtime import is_file_download_followup

    history = [{"role": "assistant", "content": "Arquivo gerado. " + ("Conteúdo útil. " * 30)}]
    assert not is_file_download_followup("Obrigado", history)


def test_agent_prompt_enforces_central_plan_execute_verify_recover_cycle():
    from app.agent_runtime import AGENT_TOOLS_SPEC

    assert "ORQUESTRADOR CENTRAL" in AGENT_TOOLS_SPEC
    assert "etapas ordenadas" in AGENT_TOOLS_SPEC
    assert "critério observável de conclusão" in AGENT_TOOLS_SPEC
    assert "compare o resultado real" in AGENT_TOOLS_SPEC
    assert "Não repita efeitos externos incertos" in AGENT_TOOLS_SPEC
    assert "pendências e links/artefatos reais" in AGENT_TOOLS_SPEC



@pytest.mark.parametrize("message", [
    {
        "content": "Vou abrir o site agora.",
        "tool_calls": [{
            "id": "call_1",
            "type": "function",
            "function": {
                "name": "browser",
                "arguments": '{"action":"open","url":"https://example.com"}',
            },
        }],
    },
    {
        "content": [{"type": "text", "text": "Executando cálculo."}],
        "tool_calls": [{
            "id": "call_2",
            "type": "function",
            "function": {
                "name": "calculate",
                "arguments": '{"expression":"2+2"}',
            },
        }],
    },
])
def test_normalize_model_message_preserves_native_tool_calls_with_content(message):
    normalized = normalize_model_message_for_tools(message)
    call = parse_tool_call(normalized, {"browser", "calculate"})
    assert call is not None
    assert call.name in {"browser", "calculate"}


def test_normalize_model_message_supports_legacy_function_call_with_content():
    message = {
        "content": "Vou calcular.",
        "function_call": {
            "name": "calculate",
            "arguments": '{"expression":"2+2"}',
        },
    }
    normalized = normalize_model_message_for_tools(message)
    call = parse_tool_call(normalized, {"calculate"})
    assert call is not None
    assert call.name == "calculate"
    assert call.arguments == {"expression": "2+2"}


def test_normalize_model_message_keeps_plain_text_when_no_tool_call_exists():
    assert normalize_model_message_for_tools({"content": "Resposta normal."}) == "Resposta normal."


def test_validate_agent_tool_call_normalizes_browser_and_bounds_arguments():
    from app.agent_runtime import validate_agent_tool_call

    result = validate_agent_tool_call(
        '{"tool":"browser","args":{"action":"scroll","delta_y":9000}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result is None

    result = validate_agent_tool_call(
        '{"tool":"browser","args":{"action":"scroll","delta_y":-1200}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result == ("browser", {"action": "scroll", "delta_y": -1200})


def test_validate_agent_tool_call_requires_explicit_file_name_and_content():
    from app.agent_runtime import validate_agent_tool_call

    result = validate_agent_tool_call(
        '{"tool":"create_file","args":{"name":"x.txt","content":"ok"}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result == ("create_file", {"name": "x.txt", "content": "ok"})

    assert validate_agent_tool_call(
        '{"tool":"create_file","args":{"name":"x.txt","content":" "}}',
        normalize_spiderfoot_target=lambda value: str(value),
    ) is None
