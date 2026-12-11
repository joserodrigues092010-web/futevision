# FuteVision

Aplicação Flask de futebol ao vivo com pesquisa recente e fontes, notificações no navegador,
contas por email/Google, plano Pro via Stripe e memória RAG opcional.

## Executar localmente

1. Duplo clique em `iniciar.bat`. O script cria `.venv`, instala as dependências e abre o site.
2. Copia `.env.example` para `.env` e preenche as credenciais.
3. Abre `http://localhost:5000`.

## Integrações

- **IA:** `anthropic`, `openai`/OpenAI-compatible ou `gemini`.
- **Jogos e odds:** API-Football (`API_FOOTBALL_KEY`). O painel só mostra fixtures realmente
  confirmados como em curso; não usa resultados terminados como dados ao vivo.
- **Notícias:** Tavily em modo `news` nas últimas 24 horas, com DuckDuckGo como alternativa.
- **Google OAuth:** regista exatamente `APP_URL/auth/google/callback` como URI de redirecionamento.
- **Stripe:** cria um preço mensal e coloca o respetivo ID em `STRIPE_PRICE_PRO`. Configura o webhook
  para `APP_URL/api/stripe/webhook` com os eventos `checkout.session.completed`,
  `customer.subscription.created`, `customer.subscription.updated` e
  `customer.subscription.deleted`.
- **Alertas push:** são usados apenas para golos, cartões vermelhos, penáltis e mudanças de resultado.
  A sessão do navegador guarda a subscrição, enquanto a chave VAPID privada é criada localmente em
  `.vapid_private.pem`. Usa HTTPS fora de localhost. No iPhone, adiciona o site ao ecrã principal antes
  de ativar as notificações.

## Dados e privacidade

As contas, quotas, estado das subscrições e memória opt-in ficam em SQLite (`futevision.db`).
A memória RAG só é ativável no Pro e pode ser apagada na conta. Os dados de jogo/notícias são
temporariamente guardados em cache no processo e são atualizados automaticamente.

## Administração

Duplo clique em `criar-senha-admin.bat`, ou executa:

```powershell
.\.venv\Scripts\python.exe scripts\create_admin_password.py
```

Coloca o hash apresentado em `ADMIN_PASSWORD_HASH` no `.env` e acede a `/admin`. Esta sessão não
conta para o limite diário do plano e não exige Google OAuth. O endereço continua protegido por senha;
não publiques o hash, mas trata a senha como credencial privada.

Não prometas resultados, não uses estes dados sem confirmar a hora, odds e termos, e usa apenas
operadores de apostas licenciados pelo SRIJ. O produto é destinado a maiores de 18 anos.

## Produção

Serve o Flask por um servidor WSGI HTTPS. Define `APP_URL`, `COOKIE_SECURE=true`,
`FLASK_SECRET_KEY` e as chaves reais do ambiente. A configuração atual com SQLite é adequada
para uma única instância; para escalar horizontalmente, migra a base de dados e o cache.

Para monitorização 24/7 real, mantém o processo do monitor num servidor permanentemente ligado. Não
corra várias cópias do servidor Flask ou receberás eventos duplicados; para várias instâncias, move a
monitorização para uma tarefa agendada/worker centralizado e partilha o estado num sistema distribuído.
