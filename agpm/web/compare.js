"use strict";

function comparisonResult({before, after, files, diff, texts}) {
  const pair = (label, values) => `<h4>${label}</h4><div class="compare-pair">${[before, after].map((info, i) =>
    `<div><strong>v${escape(info.version)}</strong><div class="compare-text">${escape(values[i])}</div></div>`
  ).join("")}</div>`;
  const sections = [pair("更新说明", [before, after].map(info => info.releaseNotes || "未提供说明"))];
  const permissions = [before, after].map(info => JSON.stringify(info.permissions, null, 2));
  if (permissions[0] !== permissions[1]) {
    sections.push(pair("声明权限已变更", permissions));
  } else {
    sections.push(`<h4>声明权限未变</h4><div class="compare-text">${permissions[0] === "{}" ? "未声明权限" : escape(permissions[0])}</div>`);
  }
  for (const [key, label] of [["title","名称"], ["description","功能说明"], ["references","引用资源"]]) {
    const values = [before, after].map(info => key === "references" ? info[key].join("\n") || "无" : info[key]);
    if (values[0] !== values[1]) sections.push(pair(label, values));
  }
  if (before.dsh || after.dsh) {
    const manifests = [before, after].map(info => JSON.stringify(info.dsh, null, 2));
    if (manifests[0] !== manifests[1]) sections.push(pair("DSH 组合清单变更", manifests));
  }
  if (files) {
    const labels = {added:"新增文件", removed:"删除文件", changed:"内容变化", executableAdded:"新增执行权限", executableRemoved:"移除执行权限"};
    const groups = Object.entries(labels).filter(([key]) => files[key].length);
    sections.push("<h4>归档文件</h4>", groups.length ? groups.map(([key, label]) =>
      `<details class="fold" ${files[key].length <= 10 ? "open" : ""}><summary>${label} · ${files[key].length}</summary>
        <div class="compare-text">${escape(files[key].join("\n"))}</div></details>`).join("") : "文件内容和执行权限未变");
  } else if (texts) {
    sections.push(pair("正文较长，展示两版全文", texts));
  } else {
    sections.push("<h4>正文变化</h4>", diff ? `<pre class="compare-text code">${diff.split("\n").map(line => {
      const style = line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : "";
      return style ? `<span class="${style}">${escape(line)}</span>` : escape(line);
    }).join("\n")}</pre>` : "正文未变");
  }
  return sections.join("");
}

function mountComparison(meta, current, versions) {
  const panel = $("versionComparison");
  const review = !versions;
  const picker = (id, label, value) => `<label>${label}<select id="${id}">${versions.map(v =>
    `<option value="${escape(v)}" ${v===value?"selected":""}>v${escape(v)}</option>`).join("")}</select></label>`;
  panel.innerHTML = `<div class="compare-controls">
    ${review ? "" : picker("compareBase", "从", current===meta.version ? versions[1] : meta.version)
      + picker("compareTarget", "到", current)}
    <button id="compareVersions">${review ? "与当前在架版 v"+escape(current)+" 对比" : "对比版本"}</button>
    </div><div id="compareResult" role="status"></div>`;
  const button = $("compareVersions"), result = $("compareResult");
  const base = $("compareBase"), target = $("compareTarget");
  if (!review) base.onchange = target.onchange = () => {
    button.disabled = base.value === target.value;
    result.textContent = button.disabled ? "请选择两个不同的版本" : "";
  };
  button.onclick = async () => {
    const from = review ? current : base.value, to = review ? meta.version : target.value;
    const url = releasePath({...meta, version:to}) + "/compare?base=" + safe(from) + (review ? "&review=true" : "");
    const controls = panel.querySelectorAll("select, button");
    controls.forEach(el => el.disabled = true);
    result.textContent = "正在对比…";
    try {
      const data = await api(url);
      if (!panel.isConnected || !$("sheet").open) return;
      if (data.before?.version !== from || data.after?.version !== to) throw new Error("对比版本不一致，请重新打开");
      result.innerHTML = comparisonResult(data);
    } catch (error) {
      result.textContent = error.message;
    } finally {
      controls.forEach(el => el.disabled = false);
    }
  };
}
