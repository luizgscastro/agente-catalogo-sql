"use strict";
// Montador de Consultas: interface local. Todo dado do banco entra via textContent (nunca innerHTML).

const TOKEN = document.querySelector('meta[name="token"]').content;
const estado = {
  colunas: [{ cab: "", ex: "" }, { cab: "", ex: "" }, { cab: "", ex: "" }],
  escolhas: {},
  plano: null,
  previa: null,
  validado: false,
  indice: null,
  filtro_valores: {},
  banco: "",
  bancos: [],
};

// ---------- utilidades ----------
const $ = (id) => document.getElementById(id);
function el(tag, attrs = {}, ...filhos) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null) n.setAttribute(k, v);
  }
  for (const f of filhos.flat()) if (f !== null && f !== undefined) n.append(f instanceof Node ? f : document.createTextNode(String(f)));
  return n;
}
async function api(rota, dados = {}) {
  const r = await fetch(rota, { method: "POST", headers: { "Content-Type": "application/json", "X-Token": TOKEN }, body: JSON.stringify({ banco: estado.banco, ...dados }) });
  const j = await r.json().catch(() => ({ erro: "Resposta inválida do servidor." }));
  if (!r.ok) throw new Error(j.erro || `Erro ${r.status}`);
  return j;
}
let toastTimer;
function toast(msg, erro = false) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.toggle("erro", erro);
  t.classList.remove("oculto");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("oculto"), erro ? 7000 : 3000);
}
function etapa(n) {
  document.querySelectorAll(".etapas li").forEach((li) => {
    const e = Number(li.dataset.etapa);
    li.classList.toggle("ativa", e === n);
    li.classList.toggle("feita", e < n);
  });
}
async function ocupado(botao, fn) {
  const texto = botao.textContent;
  botao.disabled = true;
  botao.textContent = "Aguarde…";
  try { await fn(); } catch (e) { toast(e.message, true); } finally { botao.disabled = false; botao.textContent = texto; }
}
function baixar(nome, conteudo, tipo) {
  const url = URL.createObjectURL(new Blob([conteudo], { type: tipo }));
  const a = el("a", { href: url, download: nome });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------- etapa 2: grade ----------
function desenharGrade() {
  const cab = $("grade-cab"), ex = $("grade-ex");
  cab.replaceChildren(); ex.replaceChildren();
  estado.colunas.forEach((c, i) => {
    const inCab = el("input", { type: "text", value: c.cab, placeholder: "CABEÇALHO", "aria-label": `Cabeçalho da coluna ${i + 1}` });
    const amostraCab = el("div", { class: "amostra-cab" });
    const mostrarAmostra = () => {
      const esc = estado.escolhas[c.cab];
      if (esc) { const k = esc.lastIndexOf("."); return preencherAmostra(amostraCab, esc.slice(k + 1), esc.slice(0, k)); }
      const real = estado.indice && estado.indice.colunas.find((x) => x.nome.toUpperCase() === c.cab);
      if (real) return preencherAmostra(amostraCab, real.nome);
      amostraCab.textContent = "";
    };
    inCab.addEventListener("input", () => {
      const antigo = c.cab, novo = inCab.value.trim().toUpperCase();
      for (const mapa of [estado.escolhas, estado.filtro_valores]) {
        if (antigo in mapa) { if (novo) mapa[novo] = mapa[antigo]; delete mapa[antigo]; }
      }
      c.cab = novo;
    });
    inCab.addEventListener("change", mostrarAmostra);
    const rm = el("button", { class: "remover", type: "button", title: "Remover coluna", "aria-label": "Remover coluna",
      onclick: () => { estado.colunas.splice(i, 1); delete estado.escolhas[c.cab]; desenharGrade(); } }, "×");
    cab.append(el("th", {}, inCab, rm, amostraCab));
    if (c.cab) mostrarAmostra();
    const inEx = el("input", { type: "text", value: c.ex, placeholder: "exemplo real (opcional)", "aria-label": `Exemplo da coluna ${i + 1}` });
    inEx.addEventListener("input", () => { c.ex = inEx.value; });
    ligarSugestoes(inCab, c, () => { delete estado.escolhas[c.cab]; mostrarAmostra(); inEx.focus(); });
    ex.append(el("td", {}, inEx));
  });
}
function adicionarColuna(nome = "") {
  if (estado.colunas.length >= 20) return toast("No máximo 20 colunas.", true);
  if (nome && estado.colunas.some((c) => c.cab === nome)) return toast(`${nome} já está na tabela.`);
  estado.colunas.push({ cab: nome, ex: "" });
  desenharGrade();
  if (!nome) $("grade-cab").lastElementChild.querySelector("input").focus();
}

// ---------- etapa 3: planejar ----------
function corpoPedido() {
  const cols = estado.colunas.filter((c) => c.cab);
  const exemplos = {};
  cols.forEach((c) => { if (c.ex.trim()) exemplos[c.cab] = c.ex.trim(); });
  return {
    descricao: $("descricao").value.trim(),
    cabecalhos: cols.map((c) => c.cab),
    exemplos,
    escolhas: estado.escolhas,
    manter_filtro: $("manter-filtro").checked,
    filtro_valores: Object.fromEntries(Object.entries(estado.filtro_valores).filter(([k]) => cols.some((c) => c.cab === k))),
  };
}
async function planejar() {
  const corpo = corpoPedido();
  if (!corpo.cabecalhos.length) throw new Error("Digite ao menos um cabeçalho.");
  estado.plano = await api("/api/planejar", corpo);
  estado.validado = false;
  desenharMapa();
  $("sec-fontes").classList.remove("oculto");
  ["sec-previa", "sec-consulta"].forEach((s) => $(s).classList.add("oculto"));
  etapa(3);
  $("sec-fontes").scrollIntoView({ behavior: "smooth", block: "start" });
}
function nomeTabela(q) { return q.replace(/^dbo\./, ""); }
function desenharMapa() {
  const p = estado.plano, mapa = $("mapa");
  mapa.replaceChildren();
  p.colunas.forEach((c) => {
    const card = el("div", { class: "coluna-card" + (c.status === "ok" ? "" : " falta") });
    let selo;
    if (c.status === "ok") selo = el("span", { class: "selo " + (c.confianca === "alta" ? "alta" : c.confianca === "média" ? "media" : "baixa") }, `confiança ${c.confianca}`);
    else selo = el("span", { class: "selo falta" }, c.status === "sem_juncao" ? "sem ligação" : "não encontrado");
    card.append(el("div", { class: "cab" }, el("span", { class: "nome" }, c.cabecalho), selo));
    if (c.escolhida) {
      card.append(el("div", { class: "fonte" }, `${nomeTabela(c.escolhida.tabela)}.${c.escolhida.coluna}`));
      if (c.escolhida.rotulo) card.append(el("div", { class: "rot" }, c.escolhida.rotulo));
      card.append(el("div", { class: "desc" }, c.escolhida.descricao ? `Dicionário: ${c.escolhida.descricao}` : `Motivo: ${c.escolhida.motivo}`));
      const am = el("div", { class: "amostra-card" });
      card.append(am);
      preencherAmostra(am, c.escolhida.coluna, c.escolhida.tabela);
    }
    if (c.alternativas.length > 1 || (!c.escolhida && c.alternativas.length)) {
      const sel = el("select", { "aria-label": `Trocar coluna de ${c.cabecalho}` },
        el("option", { value: "" }, "trocar por…"),
        c.alternativas.filter((a) => !c.escolhida || a.tabela !== c.escolhida.tabela || a.coluna !== c.escolhida.coluna)
          .map((a) => el("option", { value: `${a.tabela}.${a.coluna}` }, `${nomeTabela(a.tabela)}.${a.coluna} (${a.score})`)));
      sel.addEventListener("change", () => { if (sel.value) escolher(c.cabecalho, sel.value); });
      card.append(sel);
    }
    // busca livre
    const busca = el("input", { type: "text", placeholder: c.status === "ok" ? "buscar outra coluna…" : `o que é "${c.cabecalho}"? buscar…` });
    const res = el("div", { class: "busca-res oculto" });
    let timer;
    busca.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        if (busca.value.trim().length < 2) return res.classList.add("oculto");
        try {
          const r = await api("/api/buscar", { termo: busca.value });
          res.replaceChildren(...(r.resultados.length ? r.resultados.map((a) =>
            el("button", { type: "button", onclick: () => escolher(c.cabecalho, `${a.tabela}.${a.coluna}`) },
              `${nomeTabela(a.tabela)}.${a.coluna}`, a.descricao ? ` · ${a.descricao}` : "", ` · ${a.linhas_tabela} linhas`))
            : [el("div", { class: "desc" }, "nada encontrado")]));
          res.classList.remove("oculto");
        } catch (e) { toast(e.message, true); }
      }, 300);
    });
    card.append(busca, res);
    if (c.status !== "ok") card.append(el("button", { class: "btn-sec", type: "button", onclick: () => removerCabecalho(c.cabecalho) }, "Remover esta coluna"));
    mapa.append(card);
  });
  const tp = $("tabelas-plano");
  tp.replaceChildren(el("h3", {}, "Tabelas usadas"));
  p.tabelas.forEach((t) => {
    const chaves = t.chaves.length ? `ligada por ${t.chaves.map((k) => `${k.de} = ${k.para}`).join(" e ")}` : "tabela base";
    const ex = t.exemplo_no_banco === null || t.exemplo_no_banco === undefined ? "" : t.exemplo_no_banco ? " · exemplo encontrado nela" : " · exemplo NÃO encontrado nela";
    tp.append(el("div", { class: "tabela-linha" }, el("span", { class: "papel" }, `${t.alias} · ${t.papel}`),
      el("span", { class: "fonte" }, nomeTabela(t.tabela)), el("span", { class: "desc" }, `${(t.linhas || 0).toLocaleString("pt-BR")} linhas · ${chaves}${ex}`)));
  });
  const av = $("avisos");
  av.replaceChildren(...p.avisos.map((a) => el("li", {}, a)));
}
async function escolher(cab, colunaQualificada) {
  estado.escolhas[cab] = colunaQualificada;
  try { await planejar(); toast(`${cab} agora vem de ${nomeTabela(colunaQualificada)}`); } catch (e) { toast(e.message, true); }
}
function removerCabecalho(cab) {
  estado.colunas = estado.colunas.filter((c) => c.cab !== cab);
  delete estado.escolhas[cab];
  desenharGrade();
  planejar().catch((e) => toast(e.message, true));
}

// ---------- etapa 4: prévia ----------
async function gerarPrevia() {
  const p = estado.plano;
  if (!p || p.sql_previa.startsWith("-- NAO_ENCONTRADO")) throw new Error("Nenhuma coluna foi resolvida. Ajuste os cabeçalhos.");
  estado.previa = await api("/api/previa", { sql: p.sql_previa, esperados: p.esperados });
  desenharPrevia();
  $("sec-previa").classList.remove("oculto");
  $("sec-consulta").classList.add("oculto");
  etapa(4);
  $("sec-previa").scrollIntoView({ behavior: "smooth", block: "start" });
}
function desenharPrevia() {
  const v = estado.previa, conf = $("conferencia"), tab = $("tabela-previa");
  conf.replaceChildren();
  tab.replaceChildren();
  if (v.erro) {
    conf.append(el("div", { class: "conf nok" }, el("b", {}, "Erro: "), v.erro));
    return;
  }
  conf.append(el("div", { class: "conf resumo" }, `${v.linhas >= 100 ? "100+ " : v.linhas} linhas lidas · ${v.tempo_s}s`));
  if (!v.esperados.length) conf.append(el("div", { class: "conf" }, "Sem exemplo para conferir: valide olhando as linhas."));
  v.esperados.forEach((e) => conf.append(el("div", { class: "conf " + (e.encontrado ? "ok" : "nok") }, el("b", {}, e.encontrado ? "✓ " : "✗ "), `${e.coluna} = ${e.valor}`)));
  if (v.linha_com_todos !== null && v.linha_com_todos !== undefined) conf.append(el("div", { class: "conf ok" }, el("b", {}, "✓ "), `todos os exemplos juntos na linha ${v.linha_com_todos + 1}`));
  tab.append(el("thead", {}, el("tr", {}, v.colunas.map((c) => el("th", {}, c)))));
  tab.append(el("tbody", {}, v.amostra.map((linha, i) => el("tr", { class: i === v.linha_com_todos ? "alvo" : "" },
    linha.map((x) => el("td", { class: x === null ? "nulo" : "", title: x ?? "" }, x === null ? "NULL" : x.replace(/ 00:00:00(\.0+)?$/, "")))))));
  $("avisos-previa").replaceChildren(...v.avisos.map((a) => el("li", {}, a)));
}

// ---------- etapa 5: consulta ----------
async function gerarConsulta() {
  // replaneja só para aplicar a opção de filtro no SQL final, mantendo as escolhas
  estado.plano = await api("/api/planejar", corpoPedido());
  $("sql-final").textContent = estado.plano.sql_final;
  estado.validado = true;
  $("sec-consulta").classList.remove("oculto");
  etapa(5);
  $("sec-consulta").scrollIntoView({ behavior: "smooth", block: "start" });
}
function csvPrevia() {
  const v = estado.previa;
  const esc = (x) => (x === null ? "" : `"${String(x).replace(/"/g, '""')}"`);
  return "﻿" + [v.colunas.map(esc).join(";"), ...v.amostra.map((l) => l.map(esc).join(";"))].join("\r\n");
}
function pedidoClaude() {
  const c = corpoPedido();
  const ex = Object.entries(c.exemplos).map(([k, v]) => `${k} ${v}`).join(", ");
  return `/sql-busca ${c.descricao || "Preciso de uma consulta"}. Colunas: ${c.cabecalhos.join(", ")}.` + (ex ? ` Exemplo: ${ex}.` : "");
}

// ---------- biblioteca ----------
async function abrirBiblioteca() {
  const r = await api("/api/biblioteca");
  const lista = $("lista-biblioteca");
  lista.replaceChildren(...(r.itens.length ? r.itens.map((it) => el("div", { class: "item-bib" },
    el("b", {}, it.nome),
    el("div", { class: "meta" }, `${it.banco || estado.banco} · ${it.criado_por || "?"} · ${(it.criado_em || "").replace("T", " ")} · ${(it.cabecalhos || []).join(", ")}`),
    it.descricao ? el("div", { class: "desc" }, it.descricao) : null,
    el("div", { class: "linha-acoes" },
      el("button", { class: "btn-sec", type: "button", onclick: () => { navigator.clipboard.writeText(it.sql_final); toast("SQL copiado."); } }, "Copiar SQL"),
      el("button", { class: "btn-sec", type: "button", onclick: () => reabrir(it) }, "Reabrir")),
  )) : [el("p", { class: "ajuda" }, "Nenhum relatório salvo ainda.")]));
  $("gaveta").classList.remove("oculto");
}
async function reabrir(it) {
  if ((it.banco || estado.banco) !== estado.banco) await trocarBanco(it.banco || estado.banco);
  estado.colunas = (it.cabecalhos || []).map((c) => ({ cab: c, ex: "" }));
  estado.escolhas = it.escolhas || {};
  estado.filtro_valores = {};
  $("descricao").value = it.descricao || "";
  desenharGrade();
  $("gaveta").classList.add("oculto");
  planejar().catch((e) => toast(e.message, true));
}

// ---------- lista suspensa de colunas reais ----------
function semAcento(t) { return (t || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().trim(); }
function sugestoesPara(texto) {
  const ind = estado.indice;
  if (!ind) return [];
  const q = semAcento(texto);
  const itens = [];
  if (!q) {
    ind.termos.slice(0, 6).forEach((t) => itens.push({ tipo: "termo de negócio", nome: t.termo, det: `→ ${t.colunas.slice(0, 4).join(", ")}`, colAmostra: t.colunas[0] }));
    ind.colunas.filter((c) => !c.tecnica).slice(0, 10).forEach((c) => itens.push(itemColuna(c)));
    return itens;
  }
  const qn = q.replace(/[^A-Z0-9]+/g, "");
  const conceitosVistos = new Set();  // um termo por conceito, para não poluir a lista
  ind.termos.forEach((t) => {
    const tn = semAcento(t.termo);
    if (conceitosVistos.has(t.conceito)) return;
    if (tn.startsWith(q) || (q.length >= 3 && tn.includes(q))) {
      conceitosVistos.add(t.conceito);
      itens.push({ tipo: "termo de negócio", nome: t.termo, det: `→ ${t.colunas.slice(0, 4).join(", ")}`, ordem: tn === q ? -1 : 0, colAmostra: t.colunas[0] });
    }
  });
  ind.colunas.forEach((c) => {
    const cn = semAcento(c.nome).replace(/[^A-Z0-9]+/g, "");
    let ordem = null;
    if (cn === qn) ordem = 0;
    else if (cn.startsWith(qn)) ordem = 1;
    else if (qn.length >= 2 && cn.includes(qn)) ordem = 2;
    else if (q.length >= 3 && c.rotulo && semAcento(c.rotulo).includes(q)) ordem = 2.5;
    else if (q.length >= 4 && c.descricao && semAcento(c.descricao).includes(q)) ordem = 3;
    if (ordem !== null) itens.push({ ...itemColuna(c), ordem: ordem + (c.tecnica ? 2 : 0) });
  });
  itens.sort((a, b) => a.ordem - b.ordem || (b.pop || 0) - (a.pop || 0));
  // um termo de negócio igual ao nome da coluna não precisa aparecer duas vezes
  const vistos = new Set();
  return itens.filter((i) => { const k = semAcento(i.nome); if (vistos.has(k)) return false; vistos.add(k); return true; }).slice(0, 14);
}
function itemColuna(c) {
  const onde = c.n_tabelas === 1 ? `em ${c.tabelas[0]}` : `em ${c.n_tabelas} tabelas (${c.tabelas.slice(0, 2).join(", ")}${c.n_tabelas > 2 ? "…" : ""})`;
  const extra = [c.rotulo && c.rotulo.toUpperCase() !== c.nome.toUpperCase() ? `"${c.rotulo}"` : "", c.usos ? `usada ${c.usos}x em relatórios` : "", c.descricao ? `Dicionário: ${c.descricao}` : ""].filter(Boolean).join(" · ");
  return { tipo: c.conceito ? `coluna real · ${c.conceito.replace(/_/g, " ")}` : "coluna real", nome: c.nome, det: extra ? `${onde} · ${extra}` : onde, pop: c.popularidade, colAmostra: c.nome };
}
function ligarSugestoes(input, coluna, aoEscolher) {
  const th = input.parentElement;
  let lista = null, ativo = -1, itens = [];
  const fechar = () => { if (lista) { lista.remove(); lista = null; } ativo = -1; };
  const marcar = () => lista && [...lista.children].forEach((n, i) => {
    n.classList.toggle("ativo", i === ativo);
    if (i === ativo && n.mostrarAmostra) { n.mostrarAmostra(); n.scrollIntoView({ block: "nearest" }); }
  });
  const escolher = (it) => { input.value = it.nome; coluna.cab = it.nome.toUpperCase(); fechar(); aoEscolher(); };
  const abrir = () => {
    itens = sugestoesPara(input.value);
    fechar();
    lista = el("div", { class: "sugestao-lista", role: "listbox" });
    if (!itens.length) lista.append(el("div", { class: "sugestao-vazia" }, "Nenhuma coluna com esse nome. Pode manter o texto: a busca tenta pelo significado."));
    itens.forEach((it, i) => {
      const amostraIt = el("span", { class: "amostra" });
      const n = el("div", { class: "sugestao-item", role: "option" },
        el("span", { class: "tipo-sug" }, it.tipo), el("span", { class: "nome-col" }, it.nome), el("span", { class: "det" }, it.det), amostraIt);
      n.mostrarAmostra = () => { if (!amostraIt.textContent && it.colAmostra) preencherAmostra(amostraIt, it.colAmostra); };
      n.addEventListener("mousedown", (e) => { e.preventDefault(); escolher(it); });
      n.addEventListener("mouseenter", () => { ativo = i; marcar(); n.mostrarAmostra(); });
      lista.append(n);
    });
    th.append(lista);
  };
  input.addEventListener("focus", abrir);
  input.addEventListener("input", abrir);
  input.addEventListener("blur", () => setTimeout(fechar, 120));
  input.addEventListener("keydown", (e) => {
    if (!lista || !itens.length) return;
    if (e.key === "ArrowDown") { ativo = Math.min(ativo + 1, itens.length - 1); marcar(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { ativo = Math.max(ativo - 1, 0); marcar(); e.preventDefault(); }
    else if (e.key === "Enter" && ativo >= 0) { escolher(itens[ativo]); e.preventDefault(); }
    else if (e.key === "Escape") fechar();
  });
}

// ---------- atualização do catálogo ----------
async function carregarIndice() {
  estado.indice = await api("/api/colunas");
  $("chips-reais").replaceChildren(...estado.indice.mais_utilizadas.map((s) =>
    el("button", { class: "chip real", type: "button", title: `coluna real do ${estado.banco}`, onclick: () => adicionarColuna(s) }, s)));
}
async function atualizarCatalogo() {
  const sec = $("sec-atualizacao");
  sec.classList.remove("oculto");
  sec.replaceChildren(el("h2", {}, "Atualizando catálogo…"), el("p", { class: "ajuda" }, `Repassando as tabelas do ${estado.banco} (só metadados: nomes, tipos, tamanhos e ligações).`));
  const r = await api("/api/atualizar");
  const fechar = el("button", { class: "btn-fantasma escuro", type: "button", onclick: () => sec.classList.add("oculto") }, "Fechar");
  const novidade = r.adicionadas.length || r.alteradas.length || r.removidas.length;
  const lista = el("div", { class: "novidades" });
  const bloco = (titulo, itens) => itens.length && lista.append(el("div", {}, el("b", {}, `${titulo} (${itens.length}): `), el("span", { class: "fonte" }, itens.join(", "))));
  bloco("Tabelas novas", r.adicionadas);
  bloco("Tabelas alteradas", r.alteradas);
  bloco("Colunas novas", r.colunas_novas);
  bloco("Tabelas removidas", r.removidas);
  sec.replaceChildren(
    el("h2", {}, novidade ? "Catálogo atualizado: há novidades" : "Catálogo atualizado: nenhuma novidade", fechar),
    el("p", { class: "ajuda" }, `${r.tabelas} tabelas, ${r.views} views, ${r.colunas} colunas · varredura em ${r.varredura.replace("T", " ")} · ${r.segundos}s`),
    novidade ? lista : el("p", { class: "ajuda" }, "O banco está igual ao conhecimento salvo. As buscas continuam usando o catálogo."),
  );
  await carregarBancos();
  await carregarIndice();
}

// ---------- amostras de valores reais ----------
const cacheAmostra = new Map();
async function buscarAmostra(coluna, tabela) {
  const chave = `${estado.banco}|${tabela || ""}|${coluna}`;
  if (!cacheAmostra.has(chave)) cacheAmostra.set(chave, api("/api/amostra", tabela ? { coluna, tabela } : { coluna }).catch((e) => ({ valores: [], aviso: e.message })));
  return cacheAmostra.get(chave);
}
function textoAmostra(a) {
  if (a.valores && a.valores.length) return `ex.: ${a.valores.join(" · ")}`;
  return a.aviso || "sem valores";
}
async function preencherAmostra(alvo, coluna, tabela) {
  alvo.textContent = "carregando exemplos…";
  const a = await buscarAmostra(coluna, tabela);
  alvo.textContent = textoAmostra(a);
  alvo.title = a.tabela ? `de ${a.tabela.replace(/^dbo\./, "")}` : "";
}

// ---------- entender pedido (texto livre ou linhas coladas) ----------
function propostaDeAchado(res, i) {
  const a = res.achados[i], cabs = [], escolhas = {}, exemplos = {}, filtro = {};
  Object.entries(a.colunas).forEach(([j, col]) => {
    const colados = res.cabecalhos_colados;
    const cab = ((colados && colados[j]) || col).toUpperCase();
    cabs.push(cab);
    escolhas[cab] = `${a.tabela}.${col}`;
    exemplos[cab] = res.linhas[0][j];
    if (Number(j) === a.ancora) {
      const valores = res.linhas.map((l) => l[j]).filter(Boolean);
      if (valores.length > 1) filtro[cab] = valores;
    }
  });
  return { cabecalhos: cabs, escolhas, exemplos, filtro_valores: filtro };
}
function aplicarProposta(p) {
  estado.colunas = p.cabecalhos.map((c) => ({ cab: c, ex: p.exemplos[c] || "" }));
  estado.escolhas = { ...p.escolhas };
  estado.filtro_valores = { ...(p.filtro_valores || {}) };
  desenharGrade();
}
function desenharEntendimento(res, escolhido = 0) {
  const box = $("resultado-entender");
  box.classList.remove("oculto");
  box.replaceChildren();
  if (res.tipo === "texto") {
    const p = res.proposta;
    box.append(el("div", {}, el("b", {}, "Entendi: "), p.cabecalhos.length ? `colunas ${p.cabecalhos.join(", ")}` : "nenhuma coluna",
      Object.keys(p.exemplos).length ? ` · exemplo ${Object.entries(p.exemplos).map(([k, v]) => `${k} = ${v}`).join(", ")}` : ""));
  } else if (res.achados && res.achados.length) {
    box.append(el("div", {}, el("b", {}, `Encontrei suas ${res.n_linhas} linha(s) em ${res.achados.length} tabela(s)`),
      ` · ${res.modo} · ${res.segundos}s. Clique para trocar a origem:`));
    res.achados.forEach((a, i) => {
      const linha = el("div", { class: "achado" + (i === escolhido ? " escolhido" : ""), role: "button", tabindex: "0" },
        el("span", { class: "fonte" }, a.tabela.replace(/^dbo\./, "")),
        a.mestre ? el("span", { class: "selo mestre" }, "cadastro (1 linha por código)") : null,
        el("span", {}, Object.values(a.colunas).join(" + ")),
        el("span", { class: "desc" }, `${a.linhas_batidas}/${res.linhas_conferidas} linhas coladas encontradas · ${(a.linhas_tabela || 0).toLocaleString("pt-BR")} linhas`));
      const escolher = () => { aplicarProposta(propostaDeAchado(res, i)); desenharEntendimento(res, i); planejar().catch((e) => toast(e.message, true)); };
      linha.addEventListener("click", escolher);
      linha.addEventListener("keydown", (e) => { if (e.key === "Enter") escolher(); });
      box.append(linha);
    });
  }
  (res.avisos || []).forEach((a) => box.append(el("div", { class: "desc" }, `⚠ ${a}`)));
}
async function entenderPedido() {
  const texto = $("descricao").value;
  if (!texto.trim()) throw new Error("Escreva o que precisa ou cole linhas de exemplo.");
  const res = await api("/api/interpretar", { texto });
  desenharEntendimento(res);
  if (!res.proposta || !res.proposta.cabecalhos.length) return;
  aplicarProposta(res.proposta);
  etapa(2);
  await planejar();
}

// ---------- banco de dados (config/bancos.json) ----------
function fmtNum(n) { return Number(n || 0).toLocaleString("pt-BR"); }
function fmtMB(mb) { return mb >= 1024 ? `${(mb / 1024).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} GB` : `${Number(mb || 0).toLocaleString("pt-BR", { maximumFractionDigits: 1 })} MB`; }
function atualizarInfo(meta) {
  if (!meta || !meta.tabelas) { $("info-catalogo").textContent = `${estado.banco}: catálogo ainda não gerado`; return; }
  $("info-catalogo").textContent = `${meta.tabelas} tabelas · ${fmtMB(meta.tamanho_total_mb || 0)} · varrido em ${(meta.ultima_varredura || "?").replace("T", " ").slice(0, 16)}`;
}
async function carregarBancos() {
  const r = await api("/api/bancos");
  estado.bancos = r.bancos;
  if (!estado.banco) estado.banco = r.padrao;
  const sel = $("banco");
  sel.replaceChildren(...r.bancos.map((b) => el("option", { value: b.banco, disabled: b.catalogado ? null : "disabled" },
    b.catalogado ? b.rotulo : `${b.rotulo} (não catalogado)`)));
  sel.value = estado.banco;
  atualizarInfo((r.bancos.find((b) => b.banco === estado.banco) || {}).meta);
  descreverBanco();
}
function descreverBanco() {
  const b = (estado.bancos || []).find((x) => x.banco === estado.banco);
  $("banco-desc").textContent = b ? b.descricao : "";
}
async function trocarBanco(novo) {
  if (novo === estado.banco) return;
  estado.banco = novo;
  estado.escolhas = {};
  estado.filtro_valores = {};
  estado.plano = null;
  estado.previa = null;
  estado.validado = false;
  exp.tabela = null;
  cacheAmostra.clear();
  ["sec-fontes", "sec-previa", "sec-consulta"].forEach((s) => $(s).classList.add("oculto"));
  $("resultado-entender").classList.add("oculto");
  etapa(1);
  $("banco").value = novo;
  atualizarInfo((estado.bancos.find((b) => b.banco === novo) || {}).meta);
  descreverBanco();
  desenharGrade();
  await carregarIndice();
  if (!$("sec-explorar").classList.contains("oculto")) await listarTabelas();
  toast(`Agora buscando no ${novo}. Os cabeçalhos foram mantidos; as colunas serão procuradas de novo.`);
}

// ---------- explorador de tabelas e colunas ----------
const exp = { tabela: null, detalhe: null, selecionadas: new Set() };
async function abrirExplorador() {
  $("sec-explorar").classList.remove("oculto");
  await listarTabelas();
  $("sec-explorar").scrollIntoView({ behavior: "smooth", block: "start" });
  $("exp-termo").focus();
}
let timerExp;
function agendarListagem() { clearTimeout(timerExp); timerExp = setTimeout(() => listarTabelas().catch((e) => toast(e.message, true)), 300); }
async function listarTabelas() {
  const r = await api("/api/tabelas", { termo: $("exp-termo").value, ordem: $("exp-ordem").value });
  const lista = $("exp-lista");
  $("exp-total").textContent = `${fmtNum(r.total)} tabela(s)${$("exp-termo").value.trim() ? " com esse termo" : ""} no ${r.banco}`;
  lista.replaceChildren(...(r.tabelas.length ? r.tabelas.map((t) => {
    const item = el("button", { class: "exp-item" + (exp.tabela === t.tabela ? " ativo" : "") + (t.pode_select ? "" : " bloqueada"), type: "button",
      onclick: () => abrirTabela(t.tabela).catch((e) => toast(e.message, true)) },
      el("span", { class: "exp-nome" }, t.nome, t.pode_select ? null : el("span", { class: "selo baixa" }, "sem leitura")),
      t.modulo ? el("span", { class: "exp-mod" }, t.modulo) : null,
      el("span", { class: "exp-num" }, `${fmtNum(t.linhas)} linhas · ${fmtMB(t.tamanho_mb)} · ${t.n_colunas} colunas`),
      t.colunas_que_batem && t.colunas_que_batem.length ? el("span", { class: "exp-bate" }, `colunas: ${t.colunas_que_batem.join(", ")}`) : null);
    return item;
  }) : [el("p", { class: "ajuda" }, "Nenhuma tabela com esse termo. Tente outra palavra (ex.: data, quantidade, cliente, valor).")]));
}
async function abrirTabela(q) {
  const d = await api("/api/tabela", { tabela: q });
  exp.tabela = q;
  exp.detalhe = d;
  exp.selecionadas = new Set();
  document.querySelectorAll(".exp-item").forEach((n) => n.classList.toggle("ativo", n.querySelector(".exp-nome").firstChild.textContent === d.nome));
  const termo = semAcento($("exp-termo").value);
  const palavras = termo.split(/\s+/).filter((p) => p.length >= 2);
  const bate = (c) => palavras.length && palavras.every((p) => semAcento(`${c.nome} ${c.rotulo || ""} ${c.descricao || ""}`).includes(p));
  const cab = el("div", { class: "exp-cab" },
    el("h3", {}, d.nome),
    el("div", { class: "desc" }, [d.modulo, d.assunto].filter(Boolean).join(" · ") || estado.banco),
    el("div", { class: "exp-num" }, `${fmtNum(d.linhas)} linhas · ${fmtMB(d.tamanho_mb)} · ${d.n_colunas} colunas · ${d.fks} ligação(ões) declarada(s)`),
    d.pode_select ? null : el("div", { class: "aviso-bloq" }, "Seu login não lê esta tabela: dá para montar a consulta, mas a prévia não roda."));
  const filtro = el("input", { type: "text", placeholder: "filtrar colunas desta tabela…", class: "exp-filtro" });
  const corpo = el("tbody");
  const linhas = d.colunas.map((c) => {
    const chk = el("input", { type: "checkbox", "aria-label": `Selecionar ${c.nome}` });
    chk.addEventListener("change", () => { chk.checked ? exp.selecionadas.add(c.nome) : exp.selecionadas.delete(c.nome); atualizarBotaoAdd(); });
    const am = el("td", { class: "amostra-celula" });
    const verEx = el("button", { class: "link-btn", type: "button", onclick: () => preencherAmostra(am, c.nome, d.tabela) }, c.sensivel ? "dado pessoal" : "ver exemplos");
    if (c.sensivel) verEx.disabled = true;
    am.append(verEx);
    const tr = el("tr", { class: [bate(c) ? "bate" : "", c.tecnica ? "tecnica" : ""].join(" ") },
      el("td", {}, chk),
      el("td", {}, el("div", { class: "rot" }, c.rotulo || c.nome), el("div", { class: "fonte" }, c.nome, c.chave ? " 🔑" : "")),
      el("td", { class: "desc" }, c.descricao || "", c.origem_descricao && c.origem_descricao !== "DDIC" && c.origem_descricao !== "dicionário" ? el("span", { class: "origem" }, " (emprestada)") : null),
      el("td", { class: "fonte" }, c.tipo),
      el("td", { class: "desc" }, c.liga_com ? `→ ${c.liga_com}` : ""),
      am);
    tr.dataset.busca = semAcento(`${c.nome} ${c.rotulo || ""} ${c.descricao || ""}`);
    return tr;
  });
  // colunas que batem com a busca primeiro
  linhas.sort((a, b) => (b.classList.contains("bate") - a.classList.contains("bate")) || (a.classList.contains("tecnica") - b.classList.contains("tecnica")));
  corpo.append(...linhas);
  filtro.addEventListener("input", () => {
    const f = semAcento(filtro.value);
    linhas.forEach((tr) => { tr.style.display = !f || tr.dataset.busca.includes(f) ? "" : "none"; });
  });
  const tabelaCols = el("table", { class: "exp-cols" },
    el("thead", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "Coluna"), el("th", {}, "Descrição"), el("th", {}, "Tipo"), el("th", {}, "Liga com"), el("th", {}, "Valores reais"))),
    corpo);
  const add = el("button", { class: "btn-cta", type: "button", id: "btn-exp-add", disabled: "disabled", onclick: adicionarSelecionadas }, "Adicionar colunas à minha tabela");
  $("exp-detalhe").replaceChildren(cab, filtro, el("div", { class: "exp-cols-wrap" }, tabelaCols), el("div", { class: "linha-acoes direita" }, add));
}
function atualizarBotaoAdd() {
  const b = $("btn-exp-add");
  if (!b) return;
  const n = exp.selecionadas.size;
  b.disabled = n === 0;
  b.textContent = n ? `Adicionar ${n} coluna(s) à minha tabela` : "Adicionar colunas à minha tabela";
}
function cabecalhoDe(c) {
  const base = ((c.rotulo && c.rotulo.length <= 40 ? c.rotulo : c.nome) || c.nome).toUpperCase();
  let cab = base, n = 2;
  while (estado.colunas.some((x) => x.cab === cab)) cab = `${base} ${n++}`;
  return cab;
}
function gradePadraoIntocada() {
  return estado.colunas.length === 3 && estado.colunas.every((c, i) => !c.cab && !c.ex && !estado.escolhas[c.cab]);
}
function adicionarSelecionadas() {
  const d = exp.detalhe;
  if (!d || !exp.selecionadas.size) return;
  if (gradePadraoIntocada()) estado.colunas = [];
  const novas = d.colunas.filter((c) => exp.selecionadas.has(c.nome));
  for (const c of novas) {
    if (estado.colunas.length >= 20) { toast("No máximo 20 colunas.", true); break; }
    if (Object.values(estado.escolhas).includes(`${d.tabela}.${c.nome}`)) continue;
    const cab = cabecalhoDe(c);
    estado.colunas.push({ cab, ex: "" });
    estado.escolhas[cab] = `${d.tabela}.${c.nome}`;
  }
  desenharGrade();
  exp.selecionadas.clear();
  document.querySelectorAll(".exp-cols input[type=checkbox]").forEach((x) => { x.checked = false; });
  atualizarBotaoAdd();
  toast(`${novas.length} coluna(s) de ${d.nome} na sua tabela. Pode renomear os cabeçalhos à vontade.`);
  $("sec-pedido").scrollIntoView({ behavior: "smooth", block: "start" });
}
async function baixarInventario() {
  const r = await api("/api/inventario", { banco: "todos" });
  const esc = (x) => (x === null || x === undefined ? "" : `"${String(x).replace(/"/g, '""')}"`);
  const cab = ["Banco", "Tabela", "Tipo", "Módulo", "Linhas", "Tamanho (MB)", "Colunas", "Leitura liberada"];
  const linhas = r.itens.map((t) => [t.banco, t.nome, t.tipo, t.modulo || "", t.linhas, String(t.tamanho_mb).replace(".", ","), t.n_colunas, t.pode_select ? "sim" : "não"]);
  baixar("pesos-das-tabelas.csv", "﻿" + [cab, ...linhas].map((l) => l.map(esc).join(";")).join("\r\n"), "text/csv;charset=utf-8");
  toast(`${fmtNum(r.total)} tabelas · ${fmtMB(r.tamanho_total_mb)} no total`);
}

// ---------- início ----------
document.addEventListener("DOMContentLoaded", async () => {
  desenharGrade();
  $("btn-add-col").addEventListener("click", () => adicionarColuna());
  $("btn-buscar").addEventListener("click", (e) => ocupado(e.target, planejar));
  $("btn-entender").addEventListener("click", (e) => ocupado(e.target, entenderPedido));
  $("btn-previa").addEventListener("click", (e) => ocupado(e.target, gerarPrevia));
  $("btn-ajustar").addEventListener("click", () => { etapa(3); $("sec-fontes").scrollIntoView({ behavior: "smooth" }); });
  $("btn-validar").addEventListener("click", (e) => ocupado(e.target, gerarConsulta));
  $("manter-filtro").addEventListener("change", () => { if (estado.validado) gerarConsulta().catch((e) => toast(e.message, true)); });
  $("btn-copiar").addEventListener("click", () => { navigator.clipboard.writeText(estado.plano.sql_final); toast("SQL copiado. Cole no SSMS."); });
  $("btn-baixar-sql").addEventListener("click", () => baixar("consulta.sql", estado.plano.sql_final, "text/plain;charset=utf-8"));
  $("btn-baixar-csv").addEventListener("click", () => baixar("previa.csv", csvPrevia(), "text/csv;charset=utf-8"));
  $("btn-claude").addEventListener("click", () => { navigator.clipboard.writeText(pedidoClaude()); toast("Pedido copiado. Cole no Claude Code para casos mais difíceis."); });
  $("btn-salvar").addEventListener("click", (e) => ocupado(e.target, async () => {
    const r = await api("/api/salvar", { nome: $("nome-relatorio").value, sql_final: estado.plano.sql_final, descricao: $("descricao").value,
      cabecalhos: estado.colunas.map((c) => c.cab).filter(Boolean), escolhas: estado.escolhas,
      tabelas: estado.plano.tabelas.map((t) => t.tabela), validado: estado.validado,
      colunas_usadas: estado.plano.colunas.filter((c) => c.escolhida).map((c) => `${c.escolhida.tabela}.${c.escolhida.coluna}`) });
    carregarIndice().catch(() => {});
    toast(`Salvo em ${r.arquivo}`);
  }));
  $("btn-biblioteca").addEventListener("click", () => abrirBiblioteca().catch((e) => toast(e.message, true)));
  $("btn-fechar-gaveta").addEventListener("click", () => $("gaveta").classList.add("oculto"));
  $("btn-atualizar").addEventListener("click", (e) => ocupado(e.target, atualizarCatalogo));
  $("banco").addEventListener("change", (e) => trocarBanco(e.target.value).catch((er) => toast(er.message, true)));
  $("btn-explorar").addEventListener("click", (e) => ocupado(e.target, abrirExplorador));
  $("btn-explorar-2").addEventListener("click", (e) => ocupado(e.target, abrirExplorador));
  $("btn-fechar-explorar").addEventListener("click", () => $("sec-explorar").classList.add("oculto"));
  $("exp-termo").addEventListener("input", agendarListagem);
  $("exp-ordem").addEventListener("change", agendarListagem);
  $("btn-inventario").addEventListener("click", (e) => ocupado(e.target, baixarInventario));
  carregarIndice().catch((e) => toast(`Lista de colunas indisponível: ${e.message}`, true));
  try {
    await carregarBancos();
    const m = await api("/api/meta");
    $("usuario").textContent = m.usuario;
    $("chips").replaceChildren(...m.sugestoes.map((s) => el("button", { class: "chip", type: "button", onclick: () => adicionarColuna(s) }, s)));
  } catch (e) { $("info-catalogo").textContent = "catálogo indisponível"; toast(e.message, true); }
});
