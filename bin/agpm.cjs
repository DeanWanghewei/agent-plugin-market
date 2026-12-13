#!/usr/bin/env node
"use strict";

const { spawnSync, spawn } = require("node:child_process");
const path = require("node:path");
const root = path.dirname(__dirname);
const versions = ["3.15", "3.14", "3.13", "3.12", "3.11"];
const brew = process.platform === "darwin" ? ["/opt/homebrew", "/usr/local"] : [];
const candidates = process.env.AGPM_PYTHON ? [process.env.AGPM_PYTHON] :
  ["python3", ...versions.map(v => `python${v}`),
    ...brew.flatMap(prefix => versions.map(v => `${prefix}/opt/python@${v}/bin/python${v}`))];
const python = candidates.find(command => spawnSync(command, [
  "-I", "-c", "import sys; sys.exit(sys.version_info < (3, 11))"
], { stdio: "ignore" }).status === 0);
if (!python) {
  console.error("未找到可用的 Python 3.11+，请检查 AGPM_PYTHON 或 PATH。");
  process.exit(1);
}
const bootstrap = spawnSync(python, [
  "-I", path.join(__dirname, "prepare.py")
], { stdio: ["ignore", "pipe", "inherit"], encoding: "utf8" });

if (bootstrap.error || bootstrap.status !== 0) {
  if (bootstrap.error) console.error(bootstrap.error.message);
  process.exit(bootstrap.status || 1);
}

// Leave stdin and stdout exclusively to the client, including MCP stdio.
const child = spawn(bootstrap.stdout.trim(), [
  "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from agpm.cli import main; sys.exit(main())",
  root, ...process.argv.slice(2)
], { stdio: "inherit", env: { ...process.env, AGPM_NPM_LAUNCHER: __filename } });
child.on("error", (err) => {
  console.error(err.message);
  process.exitCode = 1;
});
for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) {
  process.on(signal, () => child.kill(signal));
}
child.on("exit", (status, signal) => {
  process.exitCode = status ?? (signal === "SIGINT" ? 130 : 1);
});
