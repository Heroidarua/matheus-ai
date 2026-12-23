import pytest

from app.multi_agent import should_use_multi_agent


@pytest.mark.parametrize(
    "task",
    [
        "Use multiagente para analisar este projeto",
        "Quero uma equipe de agentes para revisar a arquitetura",
        "Divida a tarefa entre agentes especializados",
        "Use uma equipe de agentes para pesquisar e auditar",
    ],
)
def test_explicit_multi_agent_requests_are_enabled(task):
    assert should_use_multi_agent(task) is True


@pytest.mark.parametrize(
    "task",
    [
        "Analise este projeto",
        "Pesquise a documentação e resuma",
        "Crie um arquivo de texto",
        "Não use multiagente nesta tarefa",
    ],
)
def test_regular_or_negated_requests_do_not_trigger_multi_agent(task):
    assert should_use_multi_agent(task) is False
