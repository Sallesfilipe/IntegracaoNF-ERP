# IntegracaoNF-ERP

![CI](https://github.com/Sallesfilipe/integracaoNF-ERP/actions/workflows/ci.yml/badge.svg)

Integração de **notas fiscais eletrônicas (NF-e)** com um **ERP**: lê o XML, valida, mostra ao operador o que falta e lança a nota no ERP como movimento de compra, com rateio por centro de custo e trilha de auditoria.

> Projeto de portfólio. Todos os dados (empresas, CNPJs, produtos, centros de custo) são **fictícios** e o ERP é **simulado**. A arquitetura reproduz um problema real de contas a pagar: notas chegam em XML e alguém precisa digitá-las no ERP, item por item.

![Lista de notas](docs/painel-lista.png)

## O problema

Toda nota de compra precisa virar um lançamento no ERP. Feito à mão, isso significa redigitar itens, escolher o produto interno equivalente ao código do fornecedor, decidir o centro de custo e conferir os totais. É lento, sujeito a erro e difícil de auditar.

## O que o sistema faz

1. **Recebe** os XMLs (upload no painel ou pasta de entrada) e valida a estrutura, a chave de acesso (dígito verificador mod 11) e o CNPJ do emitente contra a chave.
2. **Avalia** cada nota e lista *todos* os bloqueios de uma vez:
   - fornecedor não cadastrado no ERP;
   - item sem produto do ERP vinculado;
   - CFOP sem natureza de operação configurada, ou itens com naturezas diferentes;
   - rateio ausente, sem somar 100%, com centro de custo inexistente ou repetido;
   - nota destinada a outra empresa.
3. **Aprende** com o operador: o vínculo *código do fornecedor → produto do ERP* e o rateio padrão de cada fornecedor são reaproveitados nas próximas notas. Um vínculo novo libera na hora as outras notas pendentes do mesmo fornecedor.
4. **Lança** no ERP de forma **idempotente**: antes de criar, consulta se já existe movimento com aquela chave. Assim, um *timeout* depois de o ERP gravar não gera lançamento duplicado.
5. **Audita** cada ação (quem, quando, o quê) num log que o banco impede de alterar ou apagar.

![Detalhe da nota](docs/painel-nota.png)

## Arquitetura

```mermaid
flowchart LR
    XML[XML da NF-e<br/>upload ou pasta] --> P[parser<br/>validação da chave e do CNPJ]
    P --> R[(SQLite<br/>notas, vínculos,<br/>rateios, auditoria)]
    R --> E[regras<br/>funções puras]
    E -->|pendências| UI[painel Flask<br/>operador corrige]
    UI --> R
    E -->|pronta| S[serviço de lançamento<br/>idempotente]
    S --> G{{ErpGateway<br/>Protocol}}
    G --> F[InMemoryErp<br/>demo e testes]
    G -.-> REAL[ERP real<br/>SOAP / REST]
```

| Módulo | Responsabilidade |
|---|---|
| `documents.py` | CNPJ e chave de acesso de 44 dígitos (montagem, validação, decomposição) |
| `parser.py` | XML da NF-e 4.00 → objetos de domínio; recusa DOCTYPE e arquivos grandes demais |
| `rules.py` | regras de negócio em **funções puras**, sem banco nem rede; rateio sem perder centavos |
| `service.py` | orquestra recebimento, avaliação, vínculos e lançamento |
| `erp.py` | contrato `ErpGateway` (5 métodos) e um ERP falso em memória |
| `repository.py` | SQLite com consultas parametrizadas; auditoria só de inclusão (*triggers*) |
| `web.py` | painel com CSRF, cabeçalhos de segurança e escape de todo conteúdo vindo do XML |

### Decisões que valem a pena explicar

- **Dinheiro em `Decimal`, nunca em `float`.** O rateio usa o método do maior resto, então as partes sempre somam exatamente o total da nota. Um teste com 500 casos aleatórios garante isso.
- **O ERP fica atrás de uma interface.** O resto do código não sabe qual ERP existe. Para ligar num ERP de verdade (TOTVS, SAP, Omie...), basta implementar `ErpGateway` com os web services dele. Nada mais muda.
- **Regras sem efeitos colaterais.** Por isso são fáceis de testar e de explicar para quem é da área financeira.
- **Todos os problemas de uma vez.** O operador vê a lista completa do que falta, em vez de corrigir um erro e descobrir o próximo.
- **XML é entrada não confiável.** Há limite de tamanho, DOCTYPE é recusado e o conteúdo é escapado no HTML (tem teste com `<script>` na descrição do produto).

## Como rodar

Requer Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python -m nfe_bridge demo     # carrega 6 notas fictícias
python -m nfe_bridge serve    # http://127.0.0.1:8080
```

Outros comandos: `python -m nfe_bridge status`, `ingest [PASTA]` e `post-ready`.

Com Docker:

```bash
cp .env.example .env          # troque BRIDGE_SECRET_KEY
docker compose up --build     # http://127.0.0.1:8080
docker compose exec panel python -m nfe_bridge demo
```

O ERP de demonstração vive em memória e recomeça vazio a cada reinício; o banco do painel fica no volume `bridge-data`.

### Testes

```bash
pytest -q        # 50 testes
ruff check .
```

O CI (GitHub Actions) roda lint e testes em Python 3.11, 3.12 e 3.13, e o **gitleaks** procura segredos no histórico.

### Gerar outros dados fictícios

`python scripts/generate_samples.py` recria as notas de `examples/invoices/`, o cadastro do ERP falso e os vínculos iniciais da demo. Os CNPJs têm dígitos verificadores válidos, mas a base `90.000.00x` foi escolhida arbitrariamente.

## Limitações conhecidas

- Sem autenticação própria: o usuário vem do cabeçalho `X-Remote-User`, pensado para ficar atrás de um proxy com SSO. Sem ele, todas as ações aparecem como `demo`.
- Não consulta a SEFAZ nem verifica a assinatura digital do XML.
- SQLite atende um processo. Para vários servidores, troque o `repository.py` por PostgreSQL ou SQL Server.

## Próximos passos

- Captura automática pela SEFAZ (Distribuição DF-e) e por caixa de e-mail
- NFS-e (nota de serviço)
- Login com OIDC e permissões por empresa

---

### English summary

Bridge between Brazilian electronic invoices (NF-e XML) and an ERP. It parses and validates the invoices, shows operators exactly what blocks each one (unmapped products, cost-center split, operation nature) and posts them idempotently through a pluggable `ErpGateway` interface, with an append-only audit log. Flask panel, SQLite, Docker, 50 tests and CI. All data is fictional and the ERP is mocked.

## Licença

MIT
