const loginSection = document.getElementById("admin-login");
const consoleSection = document.getElementById("admin-console");
const adminForm = document.getElementById("admin-form");
const chatForm = document.getElementById("admin-chat-form");
const history = [];

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {"Content-Type": "application/json", ...(options.headers || {})},
  });
  document.getElementById("admin-refresh-live").addEventListener("click", loadLiveGames);
  document.getElementById("admin-tool-close").addEventListener("click", () =>
    document.getElementById("admin-tool-dialog").close());
  document.getElementById("admin-live-games").addEventListener("click", event => {
    const oddsButton = event.target.closest("[data-odds]");
    const analysisButton = event.target.closest("[data-analysis]");
    if (oddsButton) compareOdds(oddsButton);
    if (analysisButton) analyzeGame(analysisButton);
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Pedido falhou.");
  return data;
}

async function loadLiveGames() {
  const panel = document.getElementById("admin-live-games");
  try {
    panel.innerHTML = '<p class="muted">A atualizar jogos…</p>';
    const data = await api("/api/live");
    if (!data.fixtures.length) {
      panel.innerHTML = `<div class="feed-state"><strong>Sem jogos em curso</strong><span>${escapeHtml(data.fixture_error || "Próxima atualização dentro de 1 minuto.")}</span></div>`;
      return;
    }
    panel.innerHTML = data.fixtures.slice(0, 30).map(fixture => `
      <article class="admin-game">
        <div class="fixture-meta"><span>${escapeHtml(fixture.league)}</span><b>${fixture.minute ? fixture.minute + "'" : escapeHtml(fixture.status)}</b></div>
        <div class="score-row"><span>${escapeHtml(fixture.home)}</span><strong>${fixture.home_goals} — ${fixture.away_goals}</strong><span>${escapeHtml(fixture.away)}</span></div>
        <div class="fixture-actions">
          <button class="odds-button" data-odds="${fixture.id}" data-match="${escapeHtml(fixture.home + " vs " + fixture.away)}">Comparar odds</button>
          <button class="analysis-button" data-analysis="${fixture.id}" data-match="${escapeHtml(fixture.home + " vs " + fixture.away)}">Análise informativa com IA</button>
        </div>
      </article>
    `).join("");
  } catch (error) {
    panel.innerHTML = `<p class="form-error">${escapeHtml(error.message)}</p>`;
  }
}

function showTool(label, title, content) {
  document.getElementById("admin-tool-label").textContent = label;
  document.getElementById("admin-tool-title").textContent = title;
  document.getElementById("admin-tool-content").innerHTML = content;
  document.getElementById("admin-tool-dialog").showModal();
}

async function compareOdds(button) {
  showTool("Comparação informativa", button.dataset.match, '<p class="muted">A carregar odds…</p>');
  try {
    const data = await api(`/api/odds/${button.dataset.odds}`);
    if (!data.offers.length) {
      document.getElementById("admin-tool-content").innerHTML =
        '<div class="feed-state"><strong>Sem odds 1X2 publicadas</strong><span>A API não devolveu mercado disponível para este jogo.</span></div>';
      return;
    }
    document.getElementById("admin-tool-content").innerHTML = `
      <div class="odds-table">
        <div class="odds-row header"><span>Operador</span><span>1</span><span>X</span><span>2</span></div>
        ${data.offers.map(offer => `<div class="odds-row"><span>${escapeHtml(offer.bookmaker)}</span><span>${offer.home.toFixed(2)}</span><span>${offer.draw.toFixed(2)}</span><span>${offer.away.toFixed(2)}</span></div>`).join("")}
      </div>
    `;
  } catch (error) {
    document.getElementById("admin-tool-content").innerHTML =
      `<p class="form-error">${escapeHtml(error.message)}</p>`;
  }
}

async function analyzeGame(button) {
  showTool("Análise informativa com IA", button.dataset.match, '<p class="muted">A recolher estatísticas e odds…</p>');
  try {
    const data = await api(`/api/analysis/${button.dataset.analysis}`);
    const labels = {home: "Casa", draw: "Empate", away: "Fora"};
    const probabilities = Object.entries(data.implied_probabilities).map(([key, value]) =>
      `<div><small>${labels[key]}</small><strong>${value.toFixed(1)}%</strong><span>implícito na odd</span></div>`
    ).join("");
    const primary = data.primary_reading
      ? `<section class="primary-reading">
          <span>Leitura principal</span>
          <strong>${escapeHtml(data.primary_reading).replace(/\n/g, "<br>")}</strong>
          <small>Informação baseada nos dados atuais, não garantia de resultado</small>
        </section>`
      : "";
    document.getElementById("admin-tool-content").innerHTML =
      primary +
      (probabilities ? `<div class="best-odds">${probabilities}</div>` : "") +
      `<div class="analysis-content">${renderMarkdown(data.detailed_reply || data.reply)}</div>` +
      `<p class="legal-note">${escapeHtml(data.disclaimer)}</p>`;
  } catch (error) {
    document.getElementById("admin-tool-content").innerHTML =
      `<p class="form-error">${escapeHtml(error.message)}</p>`;
  }
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"]/g, character =>
    ({"&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;"}[character]));
}

function renderMarkdown(text) {
  return escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\n/g, "<br>");
}

function showConsole() {
  loginSection.hidden = true;
  consoleSection.hidden = false;
  loadLiveGames();
  setInterval(loadLiveGames, 60000);
}

adminForm.addEventListener("submit", async event => {
  event.preventDefault();
  const password = document.getElementById("admin-password").value;
  const submit = adminForm.querySelector("button");
  submit.disabled = true;
  document.getElementById("admin-error").textContent = "";
  try {
    await api("/api/admin/login", {
      method: "POST",
      body: JSON.stringify({password}),
    });
    document.getElementById("admin-password").value = "";
    location.href = "/";
  } catch (error) {
    document.getElementById("admin-error").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

chatForm.addEventListener("submit", async event => {
  event.preventDefault();
  const input = document.getElementById("admin-input");
  const question = input.value.trim();
  if (!question) return;
  input.value = "";
  history.push({role: "user", content: question});
  const chat = document.getElementById("admin-chat");
  chat.insertAdjacentHTML("beforeend", `<div class="msg user">${escapeHtml(question)}</div>`);
  const waiting = document.createElement("div");
  waiting.className = "msg bot";
  waiting.textContent = "A analisar com dados atuais…";
  chat.appendChild(waiting);
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({messages: history}),
    });
    history.push({role: "assistant", content: data.reply});
    waiting.innerHTML = renderMarkdown(data.reply);
  } catch (error) {
    history.pop();
    waiting.classList.add("err");
    waiting.textContent = error.message;
  }
  waiting.scrollIntoView({behavior: "smooth", block: "end"});
});

document.getElementById("admin-logout").addEventListener("click", async () => {
  await api("/api/auth/logout", {method: "POST", body: "{}"});
  location.href = "/admin";
});

api("/api/admin/session").then(data => {
  if (data.admin) showConsole();
  else if (!data.configured)
    document.getElementById("admin-error").textContent =
      "ADMIN_PASSWORD_HASH ainda não está configurado.";
});
