#!/usr/bin/env node
"use strict";

const { spawnSync, spawn } = require("node:child_process");
const path = require("node:path");
const root = path.dirname(__dirname);
const bootstrap = spawnSync(process.env.AGPM_PYTHON || "python3", [
  "-I", path.join(__dirname, "prepare.py")
], { stdio: ["ignore", "pipe", "inherit"], encoding: "utf8" });

if (bootstrap.error || bootstrap.status !== 0) {
  console.error("agpm 需要 Python 3.11+、venv 和 pip，可通过 AGPM_PYTHON 指定解释器。");
  process.exit(1);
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
