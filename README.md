# Chatbot de Folha de Pagamento

Chatbot em Python que responde perguntas sobre folha de pagamento em português, sempre citando
os registros usados, e que também consulta indicadores e legislação com fonte e conversa
livremente por meio de um LLM.

![Demonstração: consulta de salário, pergunta de seguimento, ranking, pedido recusado e taxa Selic](docs/demo.gif)

- **Folha de pagamento**: valores, descontos, datas, totais, comparações e rankings, com a fonte
  no texto (`Fonte: E001, 2025-05`) e os registros completos em JSON.
- **Web**: Selic, dólar, IPCA, CDI e salário mínimo ao vivo do Banco Central, busca livre
  opcional e uma base local de legislação trabalhista.
- **Conversa**: OpenAI ou qualquer API compatível (Groq, Ollama...). É opcional: sem LLM, a folha
  e a web continuam funcionando.
- **Memória curta**: "Quanto a Ana recebeu em maio/2025?" → "E em junho?" → "E o Bruno?" → "Qual
  foi o INSS dele?".

## Como rodar

Requer Python 3.11 ou superior: o 3.10 [saiu de suporte](https://peps.python.org/pep-0619/) em
outubro de 2026 e o pandas 3 não o aceita. O frontend requer também Node.js 18 ou superior.

```bash
git clone https://github.com/gahdante/payroll-chatbot.git
cd payroll-chatbot

python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # opcional: preencha OPENAI_API_KEY para a conversa livre
python -m app
```

A API fica em http://localhost:8000, com a documentação interativa em http://localhost:8000/docs.

Interface web, em outro terminal:

```bash
cd frontend
npm install
npm start                       # http://localhost:3000
```

Se a API estiver em outro endereço, copie `frontend/.env.example` para `frontend/.env` e ajuste
`REACT_APP_API_URL`.

Para desenvolver, `python run.py` sobe a mesma API e a reinicia a cada mudança no código.

### Com Docker

```bash
docker build -t payroll-chatbot .
docker run --rm -p 8000:8000 --env-file .env -e HOST=0.0.0.0 payroll-chatbot
```

O `.env` não entra na imagem: as chaves são passadas só na execução. A imagem é a da API; a
interface web roda como acima.

### Usando outro LLM

```bash
# Ollama, no próprio computador e sem chave
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_MODEL=llama3.2

# Groq
OPENAI_BASE_URL=https://api.groq.com/openai/v1
OPENAI_API_KEY=...
OPENAI_MODEL=...                # um modelo disponível na sua conta
```

## O que perguntar

| Pergunta | Resposta |
| --- | --- |
| Quanto recebi (líquido) em maio/2025? (Ana Souza) | R$ 8.418,75 · Fonte: E001, 2025-05 |
| Qual o total líquido de Ana Souza no 1º trimestre de 2025? | R$ 23.221,25 · Fontes: E001, 2025-01..03 |
| Qual foi o desconto de INSS do Bruno em jun/2025? | R$ 660,00 · Fonte: E002, 2025-06 |
| Quando foi pago o salário de abril/2025 do Bruno e qual o líquido? | 28/04/2025 e R$ 5.756,25 · Fonte: E002, 2025-04 |
| Qual foi o maior bônus do Bruno e em que mês? | R$ 1.200,00 em 2025-05 · Fonte: E002, 2025-05 |

Também funcionam, entre outras:

- **Comparações e rankings**: "Compare o líquido da Ana e do Bruno em maio/25", "Quem recebeu mais
  no 1º trimestre?", "Qual mês teve a maior folha?"
- **Detalhamento**: "Holerite do Bruno em abril/2025", "Salário bruto da Ana em maio", "INSS e IRRF
  da Ana de janeiro a março"
- **Períodos em vários formatos**: `maio/2025`, `mai/25`, `05/2025`, `2025-05`, `28/05/2025`,
  `1T25`, "último trimestre", "desde abril"
- **Nomes escritos de outro jeito**: sem acento ou maiúsculas, só o primeiro nome, "Anna Sousa" ou
  o ID
- **Web**: "Traga a taxa Selic atual e cite a fonte", "Qual o salário mínimo hoje?", "Como calcular
  férias proporcionais?"

## API

```bash
curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "Quanto recebi em maio/2025? (Ana Souza)"}'
```

```json
{
  "response": "Ana Souza — Maio/2025 (2025-05):\n• Salário líquido: R$ 8.418,75\n• Data de pagamento: 28/05/2025\nFonte: E001, 2025-05",
  "tool_used": "rag",
  "evidence": {
    "sources": [
      {
        "employee_id": "E001", "name": "Ana Souza", "competency": "2025-05", "payment_date": "2025-05-28",
        "base_salary": 8000.0, "bonus": 1200.0, "benefits_vt_vr": 650.0, "other_earnings": 0.0, "gross_pay": 9850.0,
        "deductions_inss": 880.0, "deductions_irrf": 551.25, "other_deductions": 0.0, "total_deductions": 1431.25,
        "net_pay": 8418.75
      }
    ],
    "employee_ids": ["E001"], "competencies": ["2025-05"],
    "total_records": 1, "truncated": false, "query_type": "single_record"
  },
  "session_id": "38453e2f-19f3-4089-ba64-8916a108c5ff"
}
```

Para continuar a conversa, reenvie o `session_id` recebido:

```bash
curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "E em junho?", "session_id": "38453e2f-19f3-4089-ba64-8916a108c5ff"}'
```

| Endpoint | O que faz |
| --- | --- |
| `POST /chat` | Conversa. `session_id` é opcional |
| `POST /chat/{session_id}` | O mesmo, com a sessão na URL |
| `GET /sessions/{session_id}/context` | Resumo da sessão: temas, funcionários e competências citados |
| `DELETE /sessions/{session_id}` | Apaga a sessão |
| `GET /sessions/stats` | Totais de sessões e mensagens |
| `GET /health` | Situação de cada dependência (`healthy` ou `degraded`) |
| `GET /metrics` | Métricas no formato do Prometheus |
| `GET /examples` | Exemplos de perguntas |

`tool_used` diz quem respondeu: `rag` (folha), `web`, `general` (LLM), `guardrail` (pedido recusado)
ou `error`.

Todos os erros têm o mesmo formato, e os de validação (422) trazem também `details`:

```json
{"error": "Sessão não encontrada", "status_code": 404, "timestamp": "2026-12-24T12:00:00+00:00"}
```

## Configuração

Tudo é opcional e fica no `.env`. Variáveis exportadas no terminal têm prioridade.

| Variável | Padrão | Para que serve |
| --- | --- | --- |
| `OPENAI_API_KEY` | vazia | Liga a conversa livre |
| `OPENAI_MODEL` | `gpt-6-luna` | Modelo usado |
| `OPENAI_BASE_URL` | OpenAI | Outro provedor com API compatível |
| `TAVILY_API_KEY` | vazia | Liga a busca livre na internet ([Tavily](https://app.tavily.com), com plano gratuito) |
| `HOST`, `PORT` | `127.0.0.1`, `8000` | Endereço da API |
| `ALLOWED_ORIGINS` | portas 3000 e 5173 locais | Origens liberadas no CORS |
| `LOG_LEVEL`, `LOG_FORMAT` | `INFO`, `text` | `LOG_FORMAT=json` grava um JSON por linha |
| `RATE_LIMIT_PER_MINUTE` | `60` | Mensagens por minuto de cada cliente; `0` desliga |
| `MAX_SESSIONS` | `1000` | Conversas guardadas em memória |

O `.env.example` lista também os ajustes finos do LLM, como tempo limite e chamadas simultâneas.
Atrás de um proxy em outra máquina, defina `FORWARDED_ALLOW_IPS` com o IP dele: sem isso, todos os
clientes contam como um só no limite de mensagens.

## Decisões técnicas

**O LLM não vê nem escreve valores da folha.** A pergunta é interpretada por regras, consultada com
pandas e respondida por um texto montado no código. Um LLM pode trocar um dígito com total
confiança, e em folha de pagamento isso é inaceitável. De quebra, a resposta sai em poucos
milissegundos, não custa nada, não muda de uma vez para outra e pode ser testada valor por valor.

**Filtro estruturado em vez de embeddings.** Embeddings servem para achar trechos parecidos em texto
livre. Aqui a pergunta tem chaves exatas (pessoa, competência, verba), e "maio/2025" e "junho/2025"
são quase iguais para um embedding, mas são respostas diferentes. A tolerância a variações fica na
leitura de nomes e datas. Se entrassem documentos como políticas internas ou acordos coletivos, aí
sim caberia uma busca vetorial, como uma terceira ferramenta do agente.

**Roteamento por regras em vez de tool calling.** O agente escolhe entre folha, web e conversa pelo
que a pergunta contém. Assim ele funciona sem LLM e é previsível. Quando nem a folha nem a web têm
o que responder ("Qual a diferença entre bruto e líquido?"), a pergunta vai para o LLM.

**Na dúvida, perguntar.** Responder com a pessoa errada expõe o salário de alguém. "Quanto recebi?"
pergunta de quem se trata, "Ana" com duas Anas na folha pede o sobrenome, "Carla Souza" não vira Ana
Souza, e "horas extras" avisa que essa verba não existe nesta folha, em vez de mostrar o líquido.
Vale também para quem digita tudo em minúsculas: em "salário de carlos em maio", o lugar da palavra
na frase indica que se trata de uma pessoa, e a resposta é que não há Carlos na folha, em vez do
salário de todos.

**Memória de parâmetros, não de texto.** Cada sessão guarda o que foi entendido da última consulta
(funcionário, período, verba). "E em junho?" troca só o período, sem depender de um LLM para reler a
conversa.

**Indicadores direto na fonte oficial.** A API do Banco Central é pública, não exige chave e devolve
o número com a data. A busca livre usa a Tavily porque a Custom Search do Google
[deixa de funcionar em 01/01/2027](https://developers.google.com/custom-search/v1/overview) e não
aceita novos clientes. Sem chave ou sem rede, a resposta vem da base local e avisa que pode estar
desatualizada.

**LLM trocável.** Os modelos aceitam opções diferentes (`temperature`, `reasoning_effort`...). Se o
escolhido recusar alguma, a API a retira e tenta de novo, então trocar de modelo é só mudar o
`.env`.

## Guardrails

| Risco | Proteção |
| --- | --- |
| Entrada maliciosa ou enorme | Remove caracteres invisíveis e de controle, limita a mensagem a 1.000 caracteres e o corpo a 16 KB |
| Prompt injection | Detecta os padrões comuns em português e inglês e não envia a mensagem ao LLM. Na folha, uma instrução escondida não tem efeito: a resposta não passa pelo modelo |
| Injection vinda da web | Descarta resultados de busca que tentam dar ordens e links que não sejam http(s) |
| Valor inventado pelo LLM | Bloqueia respostas com uma quantia que não foi digitada pela pessoa nem veio de uma fonte |
| Vazamento para terceiros | Oculta os valores da folha no histórico enviado ao LLM |
| Pedido para alterar dados | "Aumente o salário da Ana" recebe a explicação de que o chatbot só consulta |
| Abuso e custo | Limita mensagens por cliente (429 com `Retry-After`), chamadas simultâneas ao LLM e o tempo de cada uma |
| Dados pessoais nos logs | Mensagens e valores não são registrados |

## Observabilidade

Cada requisição tem um `request_id`, devolvido no cabeçalho `X-Request-ID` e presente em todos os
logs que ela gerou. Com `LOG_FORMAT=json`:

```json
{"time": "2026-12-24T14:05:38+00:00", "level": "INFO", "logger": "app.main", "request_id": "56f9479cce52", "message": "Requisição atendida", "method": "POST", "path": "/chat", "status": 200, "ms": 9.6}
```

O `/metrics` expõe a duração das requisições (`chatbot_request_seconds`), as respostas por ferramenta
(`chatbot_answers_total`), as proteções acionadas (`chatbot_guardrails_total`) e o resultado das
chamadas ao LLM (`chatbot_llm_calls_total`). O `/health` mostra se a última chamada ao LLM falhou,
por exemplo porque o modelo foi desligado pelo provedor.

## Escalabilidade

Tempo para responder com folhas sintéticas de 12 meses (mediana, `python scripts/benchmark.py`):

| Funcionários | Registros | Mês de uma pessoa | Trimestre | Folha do mês | Carga do CSV |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1.000 | 12 mil | 2,3 ms | 2,6 ms | 2,9 ms | 0,05 s |
| 10.000 | 120 mil | 2,3 ms | 2,6 ms | 4,4 ms | 0,4 s |
| 50.000 | 600 mil | 2,4 ms | 2,8 ms | 12,0 ms | 2,3 s |

Consultar uma pessoa não fica mais lento quando a empresa cresce, porque nomes, IDs e meses são
indexados na carga em vez de procurados a cada pergunta. Uma instância atende cerca de **300
mensagens de folha por segundo** (`python scripts/load_test.py`). As duas medições são de um Ryzen 5
5500 com Python 3.15.

O que mantém o consumo sob controle: evidências limitadas a 100 registros (os totais consideram
todos), cache das consultas externas, conexões reaproveitadas, e limites de sessões, de mensagens e
de chamadas ao LLM.

**O limite atual é um processo por instância**, porque as sessões ficam na memória dele. Para ir
além, na ordem em que cada passo passa a fazer falta:

| Necessidade | Caminho | O que muda no código |
| --- | --- | --- |
| Mais de uma instância | Sessões em um Redis. Sem ele, um balanceador que direcione pela URL de `POST /chat/{session_id}`, para cada conversa cair sempre na mesma instância | `ConversationMemory`, por onde passa todo o acesso às sessões |
| Folha que muda ao longo do dia ou não cabe em memória | Banco de dados com índice por funcionário e competência | A leitura e as somas em `PayrollRAG`. A interpretação das perguntas continua igual |
| Limite de mensagens global | No proxy ou no API gateway | Nada: `RATE_LIMIT_PER_MINUTE=0` |

A imagem de contêiner já existe, com `/health` para o orquestrador e `/metrics` para o monitoramento.

## Limitações

- **Não há login.** Quem acessa a API consulta o salário de qualquer pessoa. Com dados reais, é
  preciso autenticar e restringir cada um ao próprio holerite, com exceção do RH, antes de qualquer
  outra melhoria. Todas as leituras passam por `PayrollRAG._rows`, o ponto certo para esse filtro.
- **A interpretação é por regras.** Perguntas muito fora do padrão podem não ser entendidas, e
  filtros por valor ("quem ganhou mais de 5 mil?") não são aplicados. "marco", sem cedilha, é lido
  como o mês quando a frase não deixa claro que é uma pessoa.
- **As sessões se perdem quando a API reinicia**, e mudanças no CSV só valem depois disso.
- **As proteções contra prompt injection e valores inventados são heurísticas**: cobrem os casos
  comuns, não todos. A garantia forte é que o LLM não recebe os valores da folha.
- **Na conversa livre, o texto digitado vai para o provedor do LLM.** Para manter tudo dentro da
  empresa, use um modelo local pelo `OPENAI_BASE_URL`.
- **A base local de legislação é pequena** e resume regras estáveis. Valores que mudam todo ano, como
  as faixas do INSS e do IRRF, ficam para a fonte citada.
- **A interface usa o Create React App, que foi
  [descontinuado](https://react.dev/blog/2025/02/14/sunsetting-create-react-app).** Os alertas que
  restam no `npm audit` vêm dele, que só roda ao desenvolver e ao gerar o build: nenhum pacote que
  chega ao navegador tem alerta. O próximo passo é migrar para o Vite.

## Testes e qualidade

```bash
pip install -r requirements-dev.txt

pytest                                      # backend, sem acesso à internet
pytest tests/test_challenge_cases.py -v     # só os casos do desafio
cd frontend && npm test -- --watchAll=false # frontend

ruff check . && ruff format --check .       # lint e formatação
basedpyright                                # tipos
```

O GitHub Actions (`.github/workflows/ci.yml`) roda tudo isso em cada push na `main` e em cada pull
request, no Python 3.11 e no 3.15. Ele também sobe a API com `python -m app` e pela imagem Docker, e
faz uma pergunta a cada uma.

## Estrutura do projeto

```
app/
├── __main__.py             # python -m app
├── main.py                 # API: rotas, limites e erros
├── core/
│   ├── agent.py            # escolhe entre folha, web e conversa
│   ├── conversation_memory.py
│   ├── guardrails.py       # prompt injection, somente leitura e valores inventados
│   ├── llm.py              # OpenAI ou API compatível
│   ├── observability.py    # logs e métricas
│   └── rate_limit.py
├── tools/
│   ├── payroll_rag.py      # consulta a folha e monta a resposta com a fonte
│   ├── employees.py        # acha a pessoa citada na pergunta
│   ├── periods.py          # lê competências e períodos em português
│   ├── vocabulary.py       # termos da folha e o papel de cada palavra na frase
│   └── web_search.py       # Banco Central, Tavily e base local
└── utils/                  # formatação, textos, configuração e cache
data/payroll.csv            # dataset do desafio
frontend/                   # interface em React
scripts/                    # benchmark e teste de carga
tests/
Dockerfile                  # imagem da API
```

## Licença

MIT. Veja o arquivo [LICENSE](LICENSE).
