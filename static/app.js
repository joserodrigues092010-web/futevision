const chat = document.getElementById("chat");
const form = document.getElementById("form");
const input = document.getElementById("input");
const send = document.getElementById("send");
const intro = document.getElementById("intro");
const history = [];
let sessionData = {user: null};
let authMode = "login";
let liveLoading = false;
let knownNews = new Set(JSON.parse(localStorage.getItem("futevision-known-news") || "[]"));

const esc = value => String(value ?? "").replace(/[&<>"]/g, character =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;"}[character]));

function inline(text) {
  return esc(text)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}

function md(text) {
  let html = "";
  let list = false;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*[-*•]\s+(.*)/);
    if (item) {
      if (!list) {
        html += "<ul>";
        list = true;
      }
      html += `<li>${inline(item[1])}</li>`;
      continue;
    }
    if (list) {
      html += "</ul>";
      list = false;
    }
    const heading = line.match(/^#{1,4}\s+(.*)/);
    if (heading) html += `<p class="response-heading">${inline(heading[1])}</p>`;
    else if (line.trim()) html += `<p>${inline(line)}</p>`;
  }
  return html + (list ? "</ul>" : "");
}

function addMessage(cssClass, html) {
  const node = document.createElement("div");
  node.className = `msg ${cssClass}`;
  node.innerHTML = html;
  chat.appendChild(node);
  node.scrollIntoView({behavior: "smooth", block: "end"});
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {"Content-Type": "application/json", ...(options.headers || {})},
  });
  let data = {};
  try {
    data = await response.json();
  } catch {
    throw new Error("Resposta inválida do servidor.");
  }
  if (!response.ok) throw new Error(data.error || "Pedido não concluído.");
  return data;
}

function openDialog(id) {
  document.getElementById(id).showModal();
}

function setSession(data) {
  sessionData = data;
  const user = data.user;
  document.getElementById("account-button").textContent = user
    ? (data.admin ? "Conta admin" : (user.display_name || "Conta"))
    : "Entrar";
  const quota = document.getElementById("quota-line");
  if (user) {
    quota.textContent = data.admin
      ? "Administrador · IA e recursos Pro sem pagamento"
      : user.plan === "pro"
      ? `Plano Pro · ${user.email}`
      : `Plano gratuito · ${Math.max(0, data.free_daily_limit - data.usage)} análises restantes hoje`;
  } else {
    quota.textContent = "Inicia sessão para fazer perguntas à IA";
  }
  if (!data.google_configured) {
    document.getElementById("google-login").classList.add("disabled");
  }
}

async function loadSession() {
  try {
    setSession(await api("/api/session"));
  } catch (error) {
    console.error(error);
  }
}

async function ask(question) {
  if (!sessionData.user) {
    openDialog("auth-dialog");
    return;
  }
  intro.hidden = true;
  addMessage("user", esc(question));
  history.push({role: "user", content: question});
  const waiting = addMessage("bot", '<span class="dots"><i></i><i></i><i></i></span> A confirmar dados atuais…');
  send.disabled = true;
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({messages: history}),
    });
    history.push({role: "assistant", content: data.reply});
    let html = md(data.reply);
    if (data.sources.length) {
      html += `<div class="sources"><h4>Fontes · pesquisa: ${esc(data.engine)}</h4>${
        data.sources.map(source =>
          `<a href="${esc(source.url)}" target="_blank" rel="noopener" title="${esc(source.url)}">[${source.n}] ${esc(source.title)}</a>`
        ).join("")
      }</div>`;
    }
    waiting.innerHTML = html;
    await loadSession();
  } catch (error) {
    history.pop();
    waiting.className = "msg bot err";
    waiting.textContent = error.message;
  } finally {
    send.disabled = false;
    input.focus();
  }
}

function setFeedTab(name) {
  const fixtures = name === "fixtures";
  document.getElementById("fixtures-tab").classList.toggle("active", fixtures);
  document.getElementById("fixtures-tab").setAttribute("aria-selected", fixtures);
  document.getElementById("news-tab").classList.toggle("active", !fixtures);
  document.getElementById("news-tab").setAttribute("aria-selected", !fixtures);
  document.getElementById("fixtures-panel").hidden = !fixtures;
  document.getElementById("news-panel").hidden = fixtures;
}

function renderFixtures(fixtures, error) {
  const panel = document.getElementById("fixtures-panel");
  if (error) {
    panel.innerHTML = `<div class="feed-state"><strong>Feed indisponível</strong><span>${esc(error)}</span></div>`;
    return;
  }
  if (!fixtures.length) {
    panel.innerHTML = '<div class="feed-state"><span class="pulse-ball"></span><strong>Sem jogos em curso</strong><span>O painel procura novamente dentro de 1 minuto.</span></div>';
    return;
  }
  panel.innerHTML = fixtures.slice(0, 30).map(fixture => `
    <article class="fixture">
      <div class="fixture-meta"><span>${esc(fixture.league)}</span><b>${fixture.minute ? esc(fixture.minute) + "'" : esc(fixture.status)}</b></div>
      <div class="score-row"><span>${esc(fixture.home)}</span><strong>${fixture.home_goals} — ${fixture.away_goals}</strong><span>${esc(fixture.away)}</span></div>
      ${fixture.latest_event ? `<div class="latest-event">${esc(fixture.latest_event)}</div>` : ""}
      <div class="fixture-actions">
        <button class="odds-button" data-fixture="${fixture.id}" data-match="${esc(fixture.home + " vs " + fixture.away)}">Comparar odds</button>
        <button class="analysis-button" data-analyze="${fixture.id}" data-match="${esc(fixture.home + " vs " + fixture.away)}">Análise informativa com IA</button>
      </div>
    </article>
  `).join("");
}

function notifyNews(news) {
  if (Notification.permission !== "granted" || !news.length) return;
  const fresh = news.filter(item => !knownNews.has(item.url));
  if (!fresh.length) return;
  fresh.slice(0, 3).forEach(item => {
    const notification = new Notification("FuteVision · Última hora", {
      body: item.title,
      icon: "logo.svg",
      tag: item.url,
    });
    notification.onclick = () => {
      window.focus();
      window.open(item.url, "_blank", "noopener");
    };
  });
  fresh.forEach(item => knownNews.add(item.url));
  localStorage.setItem("futevision-known-news", JSON.stringify([...knownNews].slice(-100)));
}

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - base64String.length % 4) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base64), character => character.charCodeAt(0));
}

async function setPushEnabled() {
  if (!sessionData.user) {
    openDialog("auth-dialog");
    return;
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    throw new Error("Este navegador não suporta notificações push. Instala a aplicação ou usa um navegador compatível.");
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") throw new Error("Permissão de notificações não concedida.");
  const registration = await navigator.serviceWorker.ready;
  const current = await registration.pushManager.getSubscription();
  if (current) return current;
  const {public_key} = await api("/api/push/key");
  const subscription = await registration.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: urlBase64ToUint8Array(public_key),
  });
  await api("/api/push/subscription", {
    method: "POST",
    body: JSON.stringify(subscription.toJSON()),
  });
  return subscription;
}

async function togglePush() {
  const button = document.getElementById("notify-button");
  if (!sessionData.user) {
    openDialog("auth-dialog");
    return;
  }
  try {
    const registration = await navigator.serviceWorker.ready;
    const current = await registration.pushManager.getSubscription();
    if (current) {
      await api("/api/push/subscription", {
        method: "DELETE",
        body: JSON.stringify({endpoint: current.endpoint}),
      });
      await current.unsubscribe();
      button.textContent = "♢";
      button.title = "Ativar alertas no telemóvel";
      return;
    }
    await setPushEnabled();
    button.textContent = "●";
    button.title = "Desativar alertas no telemóvel";
  } catch (error) {
    alert(error.message);
  }
}

function renderNews(news, error) {
  const panel = document.getElementById("news-panel");
  if (error) {
    panel.innerHTML = `<div class="feed-state"><strong>Notícias indisponíveis</strong><span>${esc(error)}</span></div>`;
    return;
  }
  if (!news.length) {
    panel.innerHTML = '<div class="feed-state"><strong>Sem notícias recentes</strong><span>A próxima atualização automática verifica novamente.</span></div>';
    return;
  }
  panel.innerHTML = news.map(item => `
    <article class="news-item">
      <span class="news-live">ÚLTIMA HORA</span>
      <a href="${esc(item.url)}" target="_blank" rel="noopener">${esc(item.title)}</a>
      <p>${esc(item.summary)}</p>
    </article>
  `).join("");
  notifyNews(news);
}

async function loadLive() {
  if (liveLoading) return;
  liveLoading = true;
  try {
    const data = await api("/api/live");
    renderFixtures(data.fixtures, data.fixture_error);
    renderNews(data.news, data.news_error);
    document.getElementById("feed-updated").textContent =
      `Atualizado às ${new Date().toLocaleTimeString("pt-PT", {hour: "2-digit", minute: "2-digit"})}`;
  } catch (error) {
    renderFixtures([], error.message);
    renderNews([], error.message);
  } finally {
    liveLoading = false;
  }
}

async function showOdds(button) {
  if (!sessionData.user) {
    openDialog("auth-dialog");
    return;
  }

  async function showAnalysis(button) {
    if (!sessionData.user) {
      openDialog("auth-dialog");
      return;
    }
    const dialog = document.getElementById("analysis-dialog");
    const probabilities = document.getElementById("analysis-probabilities");
    const content = document.getElementById("analysis-content");
    document.getElementById("analysis-title").textContent = button.dataset.match;
    probabilities.replaceChildren();
    content.innerHTML = '<p class="muted">A recolher estatísticas e odds atuais…</p>';
    dialog.showModal();
    try {
      const data = await api(`/api/analysis/${button.dataset.analyze}`);
      const labels = {home: "Casa", draw: "Empate", away: "Fora"};
      probabilities.innerHTML = Object.keys(data.implied_probabilities).length
        ? `<div class="best-odds">${Object.entries(data.implied_probabilities).map(([key, value]) =>
            `<div><small>${labels[key]}</small><strong>${value.toFixed(1)}%</strong><span>implícito na odd</span></div>`
          ).join("")}</div>`
        : "";
      const primary = data.primary_reading
        ? `<section class="primary-reading">
            <span>Leitura principal</span>
            <strong>${inline(data.primary_reading)}</strong>
            <small>Informação baseada nos dados atuais, não garantia de resultado</small>
          </section>`
        : "";
      content.innerHTML = primary + md(data.detailed_reply || data.reply);
      document.getElementById("analysis-disclaimer").textContent = data.disclaimer;
      await loadSession();
    } catch (error) {
      content.innerHTML = `<p class="form-error">${esc(error.message)}</p>`;
    }
  }
  const dialog = document.getElementById("odds-dialog");
  const content = document.getElementById("odds-content");
  document.getElementById("odds-title").textContent = button.dataset.match;
  content.innerHTML = '<p class="muted">A carregar odds disponíveis…</p>';
  dialog.showModal();
  try {
    const data = await api(`/api/odds/${button.dataset.fixture}`);
    if (!data.offers.length) {
      content.innerHTML = '<div class="feed-state"><strong>Sem odds publicadas</strong><span>A API do jogo não devolveu mercado 1X2 para este evento.</span></div>';
      return;
    }
    const outcomes = [
      ["home", "Casa"],
      ["draw", "Empate"],
      ["away", "Fora"],
    ];
    content.innerHTML = `
      <div class="best-odds">${outcomes.filter(([key]) => data.best[key]).map(([key, label]) =>
        `<div><small>${label}</small><strong>${data.best[key].odd.toFixed(2)}</strong><span>${esc(data.best[key].bookmaker)}</span></div>`
      ).join("")}</div>
      <div class="odds-table"><div class="odds-row header"><span>Operador</span><span>1</span><span>X</span><span>2</span></div>${
        data.offers.map(offer => `<div class="odds-row"><span>${esc(offer.bookmaker)}</span><span>${offer.home.toFixed(2)}</span><span>${offer.draw.toFixed(2)}</span><span>${offer.away.toFixed(2)}</span></div>`).join("")
      }</div>
    `;
  } catch (error) {
    content.innerHTML = `<p class="form-error">${esc(error.message)}</p>`;
  }
}

function setAuthMode(mode) {
  authMode = mode;
  document.querySelectorAll("[data-auth-mode]").forEach(button =>
    button.classList.toggle("active", button.dataset.authMode === mode));
  const registering = mode === "register";
  document.querySelector(".name-field").hidden = !registering;
  document.getElementById("auth-submit").textContent = registering ? "Criar conta" : "Entrar";
  document.querySelector('[name="password"]').autocomplete = registering ? "new-password" : "current-password";
  document.getElementById("auth-error").textContent = "";
}

async function submitAuth(event) {
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.currentTarget));
  const submit = document.getElementById("auth-submit");
  submit.disabled = true;
  document.getElementById("auth-error").textContent = "";
  try {
    const data = await api(`/api/auth/${authMode}`, {
      method: "POST",
      body: JSON.stringify(values),
    });
    setSession({...sessionData, user: data.user, usage: 0, free_daily_limit: 5});
    document.getElementById("auth-dialog").close();
    await loadSession();
  } catch (error) {
    document.getElementById("auth-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
}

function showAccount() {
  const user = sessionData.user;
  if (!user) {
    openDialog("auth-dialog");
    return;
  }
  document.getElementById("account-name").textContent = user.display_name;
  document.getElementById("account-email").textContent = user.email;
  document.getElementById("plan-name").textContent = user.plan === "pro" ? "FuteVision Pro" : "Gratuito";
  document.getElementById("plan-detail").textContent = user.plan === "pro" ? "Análises sem limite diário" : "5 análises por dia";
  document.getElementById("plan-badge").textContent = user.plan === "pro" ? "Pro" : "Free";
  document.getElementById("memory-enabled").checked = user.memory_enabled;
  document.getElementById("memory-enabled").disabled = user.plan !== "pro";
  document.getElementById("upgrade-button").textContent = user.plan === "pro" ? "Gerir subscrição" : "Atualizar para Pro";
  if (sessionData.admin) {
    document.getElementById("plan-detail").textContent = "Acesso administrativo sem cobrança";
    document.getElementById("upgrade-button").hidden = true;
  } else {
    document.getElementById("upgrade-button").hidden = false;
  }
  openDialog("account-dialog");
}

async function goToBilling() {
  if (sessionData.admin) return;
  if (!sessionData.user) {
    document.getElementById("plans-dialog").close();
    openDialog("auth-dialog");
    return;
  }
  const endpoint = sessionData.user.plan === "pro"
    ? "/api/billing/portal"
    : "/api/billing/checkout";
  try {
    const data = await api(endpoint, {method: "POST", body: "{}"});
    window.location.assign(data.url);
  } catch (error) {
    const target = document.getElementById("account-dialog").open
      ? "account-error" : "quota-line";
    document.getElementById(target).textContent = error.message;
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  const question = input.value.trim();
  if (!question) return;
  input.value = "";
  ask(question);
});

document.querySelectorAll(".chips button").forEach(button =>
  button.addEventListener("click", () => ask(button.dataset.q)));
document.getElementById("fixtures-tab").addEventListener("click", () => setFeedTab("fixtures"));
document.getElementById("news-tab").addEventListener("click", () => setFeedTab("news"));
document.getElementById("fixtures-panel").addEventListener("click", event => {
  const oddsButton = event.target.closest("[data-fixture]");
  const analysisButton = event.target.closest("[data-analyze]");
  if (oddsButton) showOdds(oddsButton);
  if (analysisButton) showAnalysis(analysisButton);
});
document.getElementById("account-button").addEventListener("click", showAccount);
document.getElementById("plans-button").addEventListener("click", () => openDialog("plans-dialog"));
document.querySelectorAll("[data-close]").forEach(button =>
  button.addEventListener("click", () => document.getElementById(button.dataset.close).close()));
document.querySelectorAll("[data-auth-mode]").forEach(button =>
  button.addEventListener("click", () => setAuthMode(button.dataset.authMode)));
document.getElementById("auth-form").addEventListener("submit", submitAuth);
document.querySelectorAll("[data-upgrade]").forEach(button => button.addEventListener("click", goToBilling));
document.querySelector("[data-select-free]").addEventListener("click", () => document.getElementById("plans-dialog").close());
document.getElementById("upgrade-button").addEventListener("click", goToBilling);
document.getElementById("memory-enabled").addEventListener("change", async event => {
  try {
    await api("/api/memory", {
      method: "POST",
      body: JSON.stringify({enabled: event.target.checked}),
    });
    await loadSession();
  } catch (error) {
    event.target.checked = !event.target.checked;
    document.getElementById("account-error").textContent = error.message;
  }
});
document.getElementById("clear-memory").addEventListener("click", async () => {
  if (!window.confirm("Apagar permanentemente a memória FuteVision desta conta?")) return;
  try {
    await api("/api/memory", {method: "DELETE"});
    document.getElementById("account-error").textContent = "Memória apagada.";
  } catch (error) {
    document.getElementById("account-error").textContent = error.message;
  }
});
document.getElementById("logout-button").addEventListener("click", async () => {
  await api("/api/auth/logout", {method: "POST", body: "{}"});
  document.getElementById("account-dialog").close();
  await loadSession();
  history.length = 0;
  chat.replaceChildren();
  intro.hidden = false;
});
document.getElementById("notify-button").addEventListener("click", togglePush);
if (new URLSearchParams(location.search).has("settings")) showAccount();

async function initialize() {
  if ("serviceWorker" in navigator) {
    await navigator.serviceWorker.register("service-worker.js");
    if (sessionData.user) {
      const registration = await navigator.serviceWorker.ready;
      const subscription = await registration.pushManager.getSubscription();
      document.getElementById("notify-button").textContent = subscription ? "●" : "♢";
    }
  }
  loadLive();
  setInterval(loadLive, 60000);
}

loadSession().then(initialize);
