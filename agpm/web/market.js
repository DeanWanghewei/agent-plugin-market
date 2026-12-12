"use strict";

const $ = (id) => document.getElementById(id);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);

let user, selectedTenant, page = "market", routeVersion = 0;
let catalogRevision = 0;
const roleNames = {admin: "租户管理员", reviewer: "审阅者（只读）", publisher: "发布者", member: "成员"};
const tenant = () => selectedTenant?.id;
const tenantAPI = (suffix) => "/t/" + encodeURIComponent(tenant()) + suffix;
const safe = (value) => encodeURIComponent(value);

async function api(path, options) {
  const session = user;
  const response = await fetch("/api" + path, options);
  if (!response.ok) {
    if (response.status === 401 && session && session === user && path !== "/me") {
      await showLogin();
      throw new Error("登录已过期，请重新登录");
    }
    const error = await response.json().catch(() => ({}));
    throw Object.assign(new Error(typeof error.detail === "string" ? error.detail : "请求失败"), {status: response.status});
  }
  return response.json();
}

function post(path, body, method = "POST") {
  return api(path, {method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
}

function notify(text = "") {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

function task(fn) {
  return async (event) => {
    event?.preventDefault();
    notify();
    try {
      await fn(event);
    } catch (error) {
      if ($("sheet").open) $("sheet").scrollTop = 0;
      const target = $("sheet").open ? $("dialogError") : null;
      if (target) target.textContent = error.message;
      else notify(error.message);
    }
  };
}

function dialog(title, content) {
  $("drawer").innerHTML = `<div class="row spread"><h2>${title}</h2><button id="close" type="button">关闭</button></div>
    <div class="alert" id="dialogError" role="alert"></div>${content}`;
  $("close").onclick = () => $("sheet").close();
  if (!$("sheet").open) $("sheet").showModal();
  $("sheet").scrollTop = 0;
}

function hubMark() {
  return `<svg aria-hidden="true" width="32" height="32" viewBox="0 0 32 32" fill="currentColor">
    <path d="M1 9 16 1l15 8-15 8zM1 13l13 7v12L1 25z"/><path opacity=".65" d="m18 20 13-7v12l-13 7z"/></svg> Agent Hub`;
}

function loginArt() {
  return `<svg class="login-art" viewBox="0 0 600 405" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="glass" x1="0" y1="0" x2="1" y2=".9">
        <stop stop-color="#8efede"/><stop offset=".55" stop-color="#48cdb1"/><stop offset="1" stop-color="#12786b"/>
      </linearGradient>
      <linearGradient id="edge"><stop stop-color="#269783"/><stop offset=".5" stop-color="#66dabe"/><stop offset=".51" stop-color="#137d6e"/><stop offset="1" stop-color="#0f544e"/></linearGradient>
      <pattern id="mesh" width="100" height="56" patternUnits="userSpaceOnUse"><path d="M0 0 100 56M100 0 0 56" stroke="#a0f8df" stroke-opacity=".12"/></pattern>
      <g id="module" stroke="#9df8db" stroke-width="1.3" stroke-linejoin="round">
        <path d="M-120 0v25q0 6 10 12L-12 92q12 7 24 0l98-55q10-6 10-12V0Z" fill="url(#edge)"/>
        <path d="M-112 -9 -12 -65q12-7 24 0L112 -9q16 9 0 18L12 65q-12 7-24 0L-112 9q-16-9 0-18Z" fill="url(#glass)"/>
        <path d="M-100 0 0-56 100 0 0 56Z" opacity=".5"/>
      </g>
      <g id="point"><circle r="11" fill="#69f5bd" opacity=".18"/><circle r="4" fill="#b9ffe6"/></g>
    </defs>
    <path fill="url(#mesh)" d="M0 0h600v405H0z"/>
    <g stroke="#73d3b5" stroke-width="1.6"><path d="m0 224 78-44 75 42 80-45m140 80 77 42 92-52 58 33M38 352l164-92m181-88 85-48 89 50 43-24M82 48l130 73" stroke-dasharray="6 6"/></g>
    <use href="#point" x="78" y="180"/><use href="#point" x="450" y="299"/><use href="#point" x="468" y="124"/>
    <use href="#module" x="300" y="261" opacity=".38"/>
    <use href="#module" x="300" y="202" opacity=".76"/>
    <use href="#module" x="300" y="143"/>
    <g transform="matrix(1 .56 -1 .56 300 142)" stroke="#ebfff6" stroke-width="8" stroke-linejoin="round" stroke-linecap="round">
      <path d="m-19-17-17 17 17 17m38-34 17 17-17 17M5-24-5 24"/></g>
    <g transform="translate(124 100) scale(.30)"><use href="#module"/></g>
    <g transform="translate(493 198) scale(.38)"><use href="#module"/></g>
    <g transform="translate(155 293) scale(.22)"><use href="#module"/></g>
  </svg>`;
}

async function showLogin() {
  ++routeVersion;
  ++catalogRevision;
  user = selectedTenant = null;
  $("sheet").close();
  $("drawer").replaceChildren();
  $("page").replaceChildren();
  $("nav").replaceChildren();
  $("tools").replaceChildren();
  const providers = await api("/auth/providers");
  const passwords = providers.filter((p) => p.method === "password");
  const oauth = providers.filter((p) => p.method === "oauth");
  document.body.classList.add("signed-out");
  $("page").innerHTML = `<div class="welcome">
    <section class="intro">
      <div class="wordmark">${hubMark()}</div>
      ${loginArt()}
      <div class="intro-copy"><h2>团队插件市场</h2><p>在这里发现、发布和维护 Agent 使用的 Skill 与 MCP。</p></div>
    </section>
    <section class="access">
      <div class="access-form"><div class="wordmark">${hubMark()}</div>
      <h1>${location.hash === "#device" ? "登录并授权设备" : "欢迎回来"}</h1>
      <p>${location.hash === "#device" ? "登录后，核对终端显示的设备码。" : "登录 Agent Hub，进入你的团队空间。"}</p>
      <div role="alert" id="loginError"></div>
      ${passwords.length ? `<form id="login">
        ${passwords.length === 1 ? `<input type="hidden" name="provider" value="${escape(passwords[0].id)}">`
          : `<label class="field">登录方式<select name="provider">${passwords.map((p) =>
              `<option value="${escape(p.id)}">${escape(p.label)}</option>`).join("")}</select></label>`}
        <label class="field">${passwords[0].id === "sso" ? "SSO 账号" : "账号"}<input name="username" placeholder="请输入账号" autocomplete="username" required></label>
        <label class="field" for="pass">密码</label>
        <div class="passbox"><input id="pass" type="password" name="password" placeholder="请输入密码" autocomplete="current-password" required>
          <button type="button" id="reveal" aria-pressed="false">显示</button></div>
        <button class="primary full" type="submit">登录</button>
      </form>` : ""}
      ${oauth.map((p) => `<a class="oauth" href="/api/auth/${safe(p.id)}/start?device=${location.hash === "#device"}">使用 ${escape(p.label)} 登录</a>`).join("")}
      ${providers.length ? "" : "<p>管理员尚未配置登录方式。</p>"}
      <a href="/guide.html" class="manual">文档中心 ↗</a></div>
    </section></div>`;
  if (!$("login")) return;
  $("reveal").onclick = () => {
    const show = $("pass").type === "password";
    $("pass").type = show ? "text" : "password";
    $("reveal").textContent = show ? "隐藏" : "显示";
    $("reveal").setAttribute("aria-pressed", String(show));
  };
  $("login").onsubmit = task(async (event) => {
    const button = event.currentTarget.querySelector('[type="submit"]');
    const values = Object.fromEntries(new FormData(event.currentTarget));
    button.disabled = true;
    button.textContent = "登录中…";
    $("loginError").textContent = "";
    try {
      await post("/login", values);
    } catch (error) {
      $("loginError").textContent = error.message;
      return;
    } finally {
      button.disabled = false;
      button.textContent = "登录";
    }
    await start();
  });
}
async function start() {
  try {
    user = await api("/me");
  } catch (err) {
    if (err.status !== 401) throw err;
    await showLogin();
    return;
  }
  document.body.classList.remove("signed-out");
  document.querySelector(".brand").innerHTML = hubMark();
  selectedTenant = user.tenants.find((item) => item.id === sessionStorage.getItem("agpmTenant")) || user.tenants[0];
  await show(user.superAdmin && !selectedTenant ? "admin" : "market");
  if (location.hash === "#device") device();
}

async function show(next) {
  const revision = ++routeVersion;
  const role = selectedTenant?.role;
  const routes = [["market", "插件市场"]];
  if (role) routes.push(["releases", role === "member" ? "我的提交" : "版本管理"]);
  if (["admin", "reviewer"].includes(role)) routes.push(["metrics", "数据看板"]);
  if (role === "admin" || user.superAdmin) routes.push(["admin", "租户管理"]);
  page = routes.some(([route]) => route === next) ? next : "market";
  $("nav").innerHTML = routes.map(([route, label]) =>
    `<button data-route="${route}" ${page === route ? 'aria-current="page"' : ""}>${label}</button>`).join("")
    + '<a class="nav-doc" href="/guide.html" target="_blank" rel="noopener">文档 ↗</a>';
  for (const button of $("nav").querySelectorAll("button")) {
    button.onclick = task(() => show(button.dataset.route));
  }
  const initial = Array.from(user.username.trim())[0]?.toUpperCase() || "?";
  const roles = [user.superAdmin && "超级管理员", roleNames[role]].filter(Boolean);
  $("tools").innerHTML = `<details id="account" class="menu">
    <summary aria-label="用户菜单 · ${escape(user.username)}" title="${escape(user.username)}">
      <span class="avatar">${escape(initial)}</span></summary>
    <div class="popup">
      <div class="identity"><strong>${escape(user.username)}</strong>
        <p>${roles.join(" · ") || "未加入团队"}</p>
        ${user.tenants.length > 1 ? `<label class="field">当前团队<select id="tenant">${user.tenants.map((item) =>
          `<option value="${escape(item.id)}" ${tenant() === item.id ? "selected" : ""}>${escape(item.label)}</option>`).join("")}</select></label>`
          : selectedTenant ? `<p>${escape(selectedTenant.label)}</p>` : ""}
      </div>
      <button id="device">授权 CLI</button><button id="logout">退出登录</button>
    </div></details>`;
  if ($("tenant")) $("tenant").onchange = task(async (event) => {
    selectedTenant = user.tenants.find((item) => item.id === event.target.value);
    sessionStorage.setItem("agpmTenant", tenant());
    await show(page);
  });
  $("device").onclick = () => {
    $("account").open = false;
    device();
  };
  $("logout").onclick = task(async () => {
    await post("/logout", {});
    location.hash = "";
    sessionStorage.removeItem("agpmTenant");
    await showLogin();
  });
  $("page").innerHTML = "<p>正在加载…</p>";
  if (page === "market") return market();
  if (page === "releases") return releases(revision);
  if (page === "metrics") return metrics(revision);
  return admin(revision);
}

function market() {
  if (!selectedTenant) {
    $("page").innerHTML = "<section class='panel'><h1>等待加入团队</h1><p>请让租户管理员按用户名添加你。</p></section>";
    return;
  }
  $("page").innerHTML = `<section class="hero">${loginArt()}<h1>发现团队插件</h1><p>安装 ${escape(selectedTenant.label)} 分享的 Skill 和 MCP。</p>
    <label class="search">
      <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <circle cx="10.5" cy="10.5" r="7"/><path d="M16 16l5 5" stroke-linecap="round"/></svg>
      <input type="search" id="query" placeholder="搜索插件名称或用途" aria-label="搜索插件">
    </label>
    </section><div class="filters"><div id="filter" role="tablist" aria-label="插件类型">
      <button role="tab" aria-selected="true" data-kind="" aria-controls="cards">全部</button>
      <button role="tab" aria-selected="false" data-kind="skill" tabindex="-1" aria-controls="cards">Skill</button>
      <button role="tab" aria-selected="false" data-kind="mcp" tabindex="-1" aria-controls="cards">MCP</button>
    </div>
    <div class="row"><select id="sort" aria-label="排序">
      <option value="popular">最受欢迎</option><option value="recent">最新提交</option><option value="name">名称</option>
    </select><button id="client">客户端</button>${["admin","publisher"].includes(selectedTenant.role)
      ? '<button id="publish" class="primary">发布插件</button>' : ""}</div></div><div class="grid" id="cards" role="tabpanel" aria-live="polite"></div>`;
  $("query").oninput = task(catalog);
  const tabs = Array.from($("filter").children);
  tabs.forEach((tab, index) => {
    tab.onclick = task(async () => {
      for (const option of tabs) {
        option.setAttribute("aria-selected", String(option === tab));
        option.tabIndex = option === tab ? 0 : -1;
      }
      await catalog();
    });
    tab.onkeydown = (event) => {
      const direction = {ArrowLeft:-1, ArrowRight:1}[event.key];
      if (!direction) return;
      event.preventDefault();
      const target = tabs[(index + direction + tabs.length) % tabs.length];
      target.focus();
      target.click();
    };
  });
  $("sort").onchange = task(catalog);
  $("client").onclick = client;
  if ($("publish")) $("publish").onclick = task(() => publish());
  return catalog();
}

function catalogPath() {
  return tenantAPI("/plugins") + "?" + new URLSearchParams({
    q:$("query").value.trim(), kind:$("filter").querySelector('[aria-selected="true"]').dataset.kind, order:$("sort").value,
  });
}

async function catalog() {
  const rev = ++catalogRevision;
  const path = catalogPath();
  const items = await api(path);
  if (rev !== catalogRevision || !$("cards") || path !== catalogPath()) return;
  if (!items.length) {
    $("cards").innerHTML = $("query").value.trim() || $("filter").querySelector('[aria-selected="true"]').dataset.kind
      ? '<div class="panel blank"><h2>没有匹配的插件</h2><p>换一个关键词，或切换到「全部」。</p></div>'
      : '<div class="panel blank"><h2>团队还没有发布插件</h2><p>可以从 Git 仓库导入，也可以上传 ZIP。</p><a href="/guide.html#start">查看首次发布示例 →</a></div>';
    return;
  }
  $("cards").innerHTML = items.map(({manifest, installs30d, comments}, index) => `<article><div class="cardhead">
    <span class="tag ${manifest.type === "mcp" ? "ok" : "skill"}">${manifest.type === "mcp" ? "MCP" : "Skill"}</span>
    <h3>${escape(manifest.title)}</h3></div><p>${escape(manifest.description)}</p><div class="btm">
    <span>v${escape(manifest.version)} · 近 30 天 ${installs30d} 人安装 · ${comments} 条评论</span><button class="link" data-detail="${index}">查看详情 →</button></div></article>`).join("");
  $("cards").querySelectorAll("article").forEach((card, index) => card.onclick = () => detail(items[index]));
}

function detail(item) {
  const {manifest, source} = item;
  dialog("插件详情", `<h1>${escape(manifest.title)}</h1><p>${escape(manifest.description)}</p>
    <div class="section"><h3>来源与权限</h3><p class="source">${source.kind === "zip" ? "ZIP 上传" :
      escape(source.name) + " · " + escape(source.commit)} · v${escape(manifest.version)}</p>
    <p>${escape(JSON.stringify(manifest.permissions || {}))}</p>
    <small class="source">SHA-256　${escape(item.sha256)}</small>
    ${(manifest.inputs || []).map((input) => `<p>${escape(input.label || input.id)}${input.required ? " · 必填" : ""}
      ${input.type === "secret" ? " · 在本机输入" : ""}<br>${escape(input.help)}</p>`).join("")}</div>
    <div class="section"><h3>安装到 Agent</h3>
    <label class="field">目标 Agent<select id="target"><option value="">运行时选择</option><option value="zcode">ZCode</option><option value="codex">Codex</option></select></label>
    <label class="field">安装范围<select id="scope"><option value="user">个人全局</option><option value="project">当前项目</option></select></label>
    <p id="pathTip"></p><div class="code" id="command"></div><button class="primary" id="copy">复制命令</button></div>
    ${item.owned ? `<div class="section"><h3>提交新版本</h3><p>递增清单版本号后，通过客户端提交 ZIP 等待审核。</p>
    <div class="code">agpm push ${escape(item.tenant)}/${escape(manifest.name)} --market ${escape(location.origin)} --manifest plugin.json --bundle plugin.zip</div></div>` : ""}
    ${item.owned ? '<button id="newVersion" class="full">从此版本更新</button>' : ""}
    <section class="section"><h3>评论</h3><form id="comment-form">
      <label class="field">写评论<textarea name="body" maxlength="2000" required></textarea></label>
      <button type="submit" class="primary">发表评论</button></form>
      <div id="comment-list" aria-live="polite"></div></section>`);
  const renderCommand = () => {
    const target = $("target").value;
    $("command").textContent = `agpm install ${item.tenant}/${manifest.name}@${manifest.version} --tenant ${item.tenant} --market ${location.origin}`
      + (target ? " --agent " + target : "") + " --scope " + $("scope").value;
    $("pathTip").textContent = manifest.type === "skill" && target !== "zcode" ?
      "Codex 写入 .agents/skills，其他兼容 Agent 也可能发现该 Skill。" : "";
  };
  $("target").onchange = $("scope").onchange = renderCommand;
  $("copy").onclick = task(async () => {
    try {
      await navigator.clipboard.writeText($("command").textContent);
      $("copy").textContent = "已复制";
    } catch {
      const range = document.createRange();
      range.selectNodeContents($("command"));
      getSelection().removeAllRanges();
      getSelection().addRange(range);
      $("copy").textContent = "已选中，请手动复制";
    }
  });
  renderCommand();
  if ($("newVersion")) $("newVersion").onclick = task(() => publish(item));
  attachComments(item);
}

function attachComments(item) {
  const path = "/t/" + safe(item.tenant) + "/plugins/" + safe(item.manifest.name) + "/comments";
  const section = $("comment-list");
  const form = $("comment-form");
  const load = async (cursor) => {
    const batch = await api(path + (cursor ? "?before=" + cursor : ""));
    if (!section.isConnected || !$("sheet").open) return;
    if (!cursor) section.replaceChildren();
    else section.querySelector(".load-comments")?.remove();
    for (const comment of batch.items) {
      const entry = document.createElement("div");
      entry.className = "line";
      entry.innerHTML = `<div class="row spread"><strong>${escape(comment.label)}</strong>
        <small>${escape(new Date(comment.created * 1000).toLocaleString())}</small></div>
        <p class="comment-body">${escape(comment.body)}</p>
        ${comment.canDelete ? '<button class="link">删除评论</button>' : ""}`;
      const remove = entry.querySelector("button");
      if (remove) remove.onclick = task(async () => {
        await api(path + "/" + comment.id, {method:"DELETE"});
        await load();
        if ($("cards")) await catalog();
      });
      section.append(entry);
    }
    if (!batch.items.length && !cursor) section.textContent = "暂无评论";
    if (batch.next) {
      const more = document.createElement("button");
      more.className = "load-comments";
      more.textContent = "加载更早的评论";
      more.onclick = task(() => load(batch.next));
      section.append(more);
    }
  };
  form.onsubmit = task(async (event) => {
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await post(path, Object.fromEntries(new FormData(event.currentTarget)));
      form.reset();
      await load();
      if ($("cards")) await catalog();
    } finally {
      button.disabled = false;
    }
  });
  task(() => load())();
}

function client() {
  const alias = location.hostname.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "team";
  const tailnet = location.protocol === "http:" && location.hostname.startsWith("100.");
  dialog("连接本市场", `<p>需要 Node.js 18+ 与 Python 3.11+。<a href="/agent-plugin-market-0.2.1.tgz" download>下载客户端包</a>，在下载目录执行以下命令。</p>
    <div class="code" id="clientCommand"></div>
    <p>注册时核对管理员提供的公钥，登录后确认终端里的设备码。已注册的地址可直接使用。</p>
    <a href="/guide.html#markets" target="_blank" rel="noopener">多市场配置与登录说明 ↗</a>`);
  $("clientCommand").textContent = [
    "npm install -g ./agent-plugin-market-0.2.1.tgz",
    `agpm market add ${alias} ${location.origin} --tenant ${tenant()}${tailnet ? " --tailnet" : ""}`,
    `agpm login --market ${alias}`,
    `agpm whoami --market ${alias}`,
  ].join("\n");
}

function device() {
  dialog("授权命令行客户端", `<p>在终端执行 <code>agpm login</code> 后，把显示的 8 位设备码填到这里。确认后，这台设备上的 CLI 就能以你的身份安装插件。</p>
    <a href="/guide.html#device" target="_blank" rel="noopener">查看权限和退出方式 ↗</a>
    <form id="approve"><label class="field">设备码 · 5 分钟有效
    <input name="code" autocomplete="off" required minlength="8" maxlength="8"></label>
    <button class="primary">检查设备</button></form><div id="deviceInfo"></div>`);
  const form = $("approve");
  let inspection = 0;
  form.elements.code.oninput = () => {
    ++inspection;
    $("deviceInfo").replaceChildren();
  };
  form.onsubmit = task(async () => {
    const revision = ++inspection;
    $("deviceInfo").replaceChildren();
    const code = form.elements.code.value;
    const entry = await post("/device/approve", {code, action:"inspect"});
    if (!form.isConnected || !$("sheet").open || revision !== inspection) return;
    $("deviceInfo").innerHTML = `<div class="hint">设备 ${escape(entry.name)} · 允许读取和安装本人有权限的插件${entry.publish ? "，以及提交本人插件的新版本" : ""}</div>
      <button id="accept" class="primary">确认授权</button>`;
    $("accept").onclick = task(async () => {
      await post("/device/approve", {code, action:"approve"});
      if (form.isConnected && revision === inspection) $("deviceInfo").textContent = "已授权，请返回终端";
    });
  });
}

async function publish(previous = null) {
  const revision = routeVersion;
  const prior = previous?.source;
  const currentTenant = tenant();
  const admin = selectedTenant.role === "admin";
  const sources = ["admin", "publisher"].includes(selectedTenant.role) ? await api(tenantAPI("/sources")) : [];
  if (revision !== routeVersion || currentTenant !== tenant()) return;
  const mode = prior?.kind === "zip" ? "zip" : prior?.kind === "git" && sources.includes(prior.name) ? "mirror" : "remote";
  dialog(previous ? "更新插件" : "发布插件", `<div class="row spread">
    <span class="muted">${escape(selectedTenant.label)}</span><a href="/guide.html#start" target="_blank" rel="noopener">发布与维护指南 ↗</a>
    </div><form id="importForm" class="section">
    <h3>选择插件来源</h3>
    <div class="choices">${[["remote","Git / GitHub"],["zip","上传 ZIP"],["mirror","登记源"]].map(([key,label]) =>
      `<label><input type="radio" name="mode" value="${key}" ${mode === key ? "checked" : ""}>${label}</label>`).join("")}</div>
    <fieldset id="remote"><label class="field">公开仓库地址<input type="url" required name="repository" placeholder="https://github.com/owner/repo"
      value="${escape(prior?.kind === "remote" ? prior.name : "")}"></label>
      <label class="field">分支、标签或提交号<input name="ref" placeholder="留空使用默认分支" value="${escape(prior?.ref)}"></label>
      <p>支持 GitHub、GitLab 和管理员允许的 Git 主机。粘贴仓库首页链接，下一步选择插件目录。</p></fieldset>
    <fieldset id="zip"><label class="field">选择 ZIP 文件<input name="bundle" type="file" accept=".zip,application/zip" required></label>
      <p>可包含一层或多层文件夹。Skill 需要 SKILL.md，MCP 需要 plugin.json 和可运行文件。最大 32 MiB。</p></fieldset>
    <fieldset id="mirror">${sources.length ? `<label class="field">登记的 Git 仓库<select name="source">${sources.map((source) =>
      `<option ${source === prior?.name ? "selected" : ""}>${escape(source)}</option>`).join("")}</select></label>` :
      '<p>本团队还没有可用的登记源。私有 GitHub 或 Gitea 仓库请联系管理员登记只读镜像，也可以上传 ZIP。</p>'}</fieldset>
    <button class="primary full" id="readSource">读取插件</button></form>
    <form id="upload" class="section" hidden>
      <div class="row spread"><h3>确认插件信息</h3><button class="link" id="back" type="button">重新选择来源</button></div>
      <p id="revision" class="source"></p>
      <label class="field">插件目录<select name="folder"></select></label>
      <div class="row"><label class="field">插件标识<input name="slug" readonly></label>
      <label class="field">版本号<input name="version" required pattern="[0-9]+[.][0-9]+[.][0-9]+" placeholder="1.0.0"></label></div>
      <small id="versionHint"></small>
      <label class="field">显示名称<input name="title" maxlength="1000" required></label>
      <label class="field">功能说明<textarea name="description" maxlength="1000" required></textarea></label>
      <details><summary id="fileCount"></summary><ul id="fileList"></ul></details>
      <p id="permissions" class="source"></p>
      <button class="primary full" id="submitVersion">${admin ? "校验并发布" : "校验并送审"}</button>
      <p>${admin ? "以管理员身份确认以上文件和权限，发布后团队成员即可安装。" : "提交后可在版本管理中跟踪管理员的审核结果。"}</p>
    </form>`);
  const sourceForm = $("importForm"), form = $("upload"), fields = form.elements;
  let preview;
  const updateMode = () => {
    const choice = sourceForm.elements.mode.value;
    for (const group of sourceForm.querySelectorAll("fieldset")) {
      group.disabled = group.hidden = group.id !== choice;
    }
    $("readSource").disabled = choice === "mirror" && !sources.length;
  };
  updateMode();
  sourceForm.onchange = updateMode;
  const current = () => preview.choices[fields.folder.selectedIndex];
  const fill = () => {
    const item = current(), meta = item.manifest;
    fields.slug.value = meta.name || "";
    fields.title.value = previous?.manifest.title || meta.title || meta.name || "";
    fields.description.value = meta.description || "";
    fields.version.value = item.suggestion || meta.version || "1.0.0";
    if (item.suggestion && /^\d+\.\d+\.\d+$/.test(meta.version)) {
      const parts = meta.version.split(".").map(Number);
      const suggested = item.suggestion.split(".").map(Number);
      const different = parts.findIndex((v,i) => v !== suggested[i]);
      if (different >= 0 && parts[different] > suggested[different]) fields.version.value = meta.version;
    }
    $("versionHint").textContent = item.suggestion ? "已建议下一个补丁版本，可手动调整。" : "首次发布可从 1.0.0 开始。";
    $("fileCount").textContent = "检查将要分发的 " + item.files.length + " 个文件";
    $("fileList").innerHTML = item.files.map((file) => `<li>${escape(file)}</li>`).join("");
    $("permissions").textContent = meta.type === "mcp" ?
      "权限声明 " + JSON.stringify(meta.permissions || {}) + " · 变量 " + (meta.inputs || []).map(i => i.label || i.id).join("、") : "";
  };
  fields.folder.onchange = fill;
  $("back").onclick = () => {
    form.hidden = true;
    sourceForm.hidden = false;
    $("dialogError").textContent = "";
  };
  sourceForm.onsubmit = task(async () => {
    const button = $("readSource");
    if (button.disabled || sourceForm.dataset.busy) return;
    sourceForm.dataset.busy = "true";
    const payload = new FormData(sourceForm);
    button.disabled = true;
    button.textContent = "正在读取文件和版本信息…";
    try {
      preview = await api(tenantAPI("/preview"), {method:"POST",body:payload});
      if (!sourceForm.isConnected || !$("sheet").open) return;
      if (previous) {
        preview.choices = preview.choices.filter((c) => c.manifest.name === previous.manifest.name);
        if (!preview.choices.length) throw new Error("未找到同名插件，请确认插件标识和分支。");
      }
      fields.folder.innerHTML = preview.choices.map(({folder,manifest}) =>
        `<option value="${escape(folder)}" ${folder === prior?.folder ? "selected" : ""}>${escape(folder || "根目录")} · ${escape(manifest.name)} (${escape(manifest.type)})</option>`).join("");
      $("revision").textContent = preview.origin.commit ? "已固定提交 " + preview.origin.commit.slice(0,12) : "已读取 ZIP";
      fill();
      sourceForm.hidden = true;
      form.hidden = false;
    } finally {
      delete sourceForm.dataset.busy;
      button.disabled = false;
      button.textContent = "读取插件";
    }
  });
  form.onsubmit = task(async () => {
    const button = $("submitVersion");
    button.disabled = true;
    const manifest = {...current().manifest, version:fields.version.value.trim(),
                      title:fields.title.value.trim(), description:fields.description.value.trim()};
    const payload = new FormData();
    payload.set("preview_token", preview.token);
    payload.set("folder", fields.folder.value);
    payload.set("manifest", JSON.stringify(manifest));
    if (admin) payload.set("publish_now", "true");
    try {
      const result = await api(tenantAPI("/releases"), {method:"POST", body:payload});
      if (!form.isConnected || !$("sheet").open || revision !== routeVersion) return;
      $("sheet").close();
      await show("releases");
      notify(result.status === "published" ? manifest.title + " v" + manifest.version + " 已发布" : "版本已送审");
    } finally {
      button.disabled = false;
    }
  });
}
async function releases(revision) {
  const items = await api(tenantAPI("/reviews"));
  if (revision !== routeVersion) return;
  const role = selectedTenant.role;
  $("page").innerHTML = `<div class="title"><h1>版本管理</h1>${["admin","publisher"].includes(role)
    ? '<button id="publish" class="primary">发布插件</button>' : ""}</div>
    <section class="panel">${items.map(({descriptor, status, submitter, review_note}, index) => `
      <div class="line row spread"><span><strong>${escape(descriptor.manifest.title)}</strong>
      · v${escape(descriptor.manifest.version)} · ${escape(submitter)}
      ${review_note ? "<br>" + escape(review_note) : ""}</span>
      <span class="tag">${({pending:"待审核", published:"已发布", rejected:"已驳回", withdrawn:"已下架", revoked:"已撤销"})[status]}</span>
      ${submitter === user.username ? `<button data-update="${index}">更新版本</button>` : ""}
      <button data-review="${index}">查看</button></div>`).join("") || "<p>暂无版本</p>"}</section>`;
  if ($("publish")) $("publish").onclick = task(() => publish());
  for (const button of $("page").querySelectorAll("[data-update]")) {
    button.onclick = task(() => publish(items[button.dataset.update].descriptor));
  }
  for (const button of $("page").querySelectorAll("[data-review]")) {
    button.onclick = () => review(items[button.dataset.review]);
  }
}

function review(item) {
  const data = item.descriptor, meta = data.manifest;
  const path = "/releases/" + safe(meta.name) + "/" + safe(meta.version);
  const canReview = selectedTenant.role === "admin" && item.status === "pending";
  const canRemove = selectedTenant.role === "admin" && item.status === "published";
  const actions = canReview ? {publish:"批准发布", reject:"驳回"} : canRemove ? {withdraw:"下架", revoke:"撤销"} : {};
  dialog("审查版本", `<h3>${escape(meta.title)} · v${escape(meta.version)}</h3>
    <p>${escape(meta.description)}</p><p class="source">制品摘要 ${escape(data.sha256)}</p>
    <p class="source">来源 · ${data.source.kind === "zip" ? "ZIP" : escape(data.source.name) + " · " + escape(data.source.commit)} ${escape(data.source.folder)}</p>
    <p>清单声明 ${escape(JSON.stringify(meta.permissions || {}))}</p>
    <a href="/api${tenantAPI(path + "/review-artifact")}">下载待审归档</a>
    <details class="section"><summary>查看制品文件清单（${data.files.length}）</summary>
    <ul>${data.files.map((name) => "<li>" + escape(name) + "</li>").join("")}</ul></details>
    ${Object.keys(actions).length ? `<form id="review"><label class="field">审核理由<input name="note" required maxlength="500"></label>
      <div class="row">${Object.entries(actions).map(([key,label]) => `<button name="decision" value="${key}">${label}</button>`).join("")}</div></form>` : ""}`);
  if ($("review")) $("review").onsubmit = task(async (event) => {
    const form = event.currentTarget;
    const note = new FormData(form).get("note");
    await post(tenantAPI(path + "/review"), {note, decision:event.submitter.value, sha256:data.sha256});
    if (!form.isConnected || !$("sheet").open) return;
    $("sheet").close();
    await show("releases");
  });
}

async function metrics(revision) {
  $("page").innerHTML = '<div class="title"><h1>数据看板</h1><select id="days"><option>30</option><option>7</option></select></div><div id="metrics"></div>';
  $("days").setAttribute("aria-label", "统计范围（天）");
  const load = task(async () => {
    const days = $("days").value;
    const result = await api(tenantAPI("/metrics?days=" + days));
    if (revision !== routeVersion || $("days").value !== days) return;
    const counts = Object.fromEntries(result.counts.map((item) => [item.stage, item.total]));
    const installed = counts.installed || 0, failed = counts.failed || 0;
    const verified = counts.verified || 0, verifyFailed = counts.verify_failed || 0;
    const percent = (yes, total) => total ? (100 * yes / total).toFixed(1) + "%" : "—";
    const panel = (title, rows, key) => `<div class="panel"><h3>${title}</h3>${rows.map((item) =>
      `<div class="row line spread"><span>${escape(item[key])}</span><strong>${item.total}</strong></div>`).join("") || "<p>暂无数据</p>"}</div>`;
    $("metrics").innerHTML = `<p>最近 ${days} 天</p><div class="stats stack">
      ${[["安装人数", result.users], ["成功写入", installed], ["写入成功率", percent(installed, installed + failed)],
        ["验证通过率", percent(verified, verified + verifyFailed)]].map(([label,n]) =>
          `<div class="panel"><p>${label}</p><div class="num">${n}</div></div>`).join("")}</div>
      <div class="split">${panel("热门插件", result.popular,"name")}${panel("Agent 分布", result.agents,"agent")}</div>
      <div class="split">${panel("每日首次写入", result.trend, "day")}
      ${panel("失败原因",result.failures.map((row) => ({...row,reason:({
        configuration:"配置冲突或写入失败",verification:"验证失败",download:"下载失败",runtime:"运行环境",
      })[row.reason] || "其他"})),"reason")}</div>`;
  });
  $("days").onchange = load;
  await load();
}

async function admin(revision) {
  const canManage = selectedTenant?.role === "admin";
  const [platform, members] = await Promise.all([
    user.superAdmin ? api("/admin/tenants") : [],
    canManage ? api(tenantAPI("/members")) : [],
  ]);
  if (revision !== routeVersion) return;
  $("page").innerHTML = `<div class="title"><h1>租户管理</h1></div><div class="split">
    ${canManage ? `<section class="panel"><h2>${escape(selectedTenant.label)} · 成员</h2>
      ${members.map((item) => `<div class="line row spread"><span>${escape(item.user)}</span><span class="tag">${roleNames[item.role]}</span></div>`).join("")}
      <form id="member"><label class="field">用户名<input name="username" required></label>
      <label class="field">角色<select name="role">${Object.entries(roleNames).map(([key,label]) =>
          `<option value="${key}">${label}</option>`).join("")}<option value="remove">移除成员</option></select></label>
      <button class="primary">保存角色</button></form></section>` : ""}
    ${user.superAdmin ? `<section class="panel"><h2>平台租户</h2>
      ${platform.map((item) => `<div class="line">${escape(item.label)} · ${escape(item.id)}</div>`).join("")}
      <form id="create"><label class="field">租户标识<input name="id" required pattern="[a-z0-9]+(-[a-z0-9]+)*"></label>
      <label class="field">名称<input name="label" required></label>
      <label class="field">首位管理员 用户名<input name="admin" required></label>
      <button class="primary">创建租户</button></form></section>` : ""}</div>`;
  if ($("create")) $("create").onsubmit = task(async (event) => {
    await post("/admin/tenants", Object.fromEntries(new FormData(event.currentTarget)));
    if (revision !== routeVersion) return;
    const updated = await api("/me");
    if (revision !== routeVersion) return;
    user = updated;
    selectedTenant ||= user.tenants[0];
    await show("admin");
  });
  if ($("member")) $("member").onsubmit = task(async (event) => {
    await post(tenantAPI("/members"), Object.fromEntries(new FormData(event.currentTarget)), "PUT");
    if (revision === routeVersion) await show("admin");
  });
}

task(start)();
