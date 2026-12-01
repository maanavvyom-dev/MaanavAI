const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const path = require("node:path");

const projectRoot = path.resolve(__dirname, "..");
const serverEntry = path.join(
  projectRoot,
  "mcp-filesystem",
  "node_modules",
  "@modelcontextprotocol",
  "server-filesystem",
  "dist",
  "index.js",
);
const child = spawn(process.execPath, [serverEntry, projectRoot], {
  stdio: ["pipe", "pipe", "pipe"],
  windowsHide: true,
});
let serverLog = "";
let serverOutput = "";
child.stdout.on("data", (chunk) => { serverOutput += chunk.toString("utf8"); });
child.stderr.setEncoding("utf8");
child.stderr.on("data", (chunk) => { serverLog += chunk; });
child.on("error", (error) => { serverLog += `\n${error.message}`; });
const input = createInterface({ input: child.stdout });
const pending = new Map();
let requestId = 0;

input.on("line", (line) => {
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    return;
  }
  if (message.id !== undefined && pending.has(message.id)) {
    const { resolve, reject, timer } = pending.get(message.id);
    clearTimeout(timer);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message || "MCP request failed"));
    else resolve(message.result);
  }
});

child.on("exit", (code) => {
  for (const [, item] of pending) {
    clearTimeout(item.timer);
    item.reject(new Error(`Filesystem MCP exited before replying (code ${code}).`));
  }
  pending.clear();
});

function request(method, params = {}) {
  const id = ++requestId;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      reject(new Error(
        `Timed out waiting for MCP ${method}. stderr: ${serverLog.trim()} ` +
        `stdout: ${serverOutput.slice(-1000).trim()}`
      ));
    }, 10000);
    pending.set(id, { resolve, reject, timer });
    child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
  });
}

async function main() {
  try {
    const initialized = await request("initialize", {
      protocolVersion: "2025-06-18",
      capabilities: {},
      clientInfo: { name: "maanav-filesystem-check", version: "1.0.0" },
    });
    child.stdin.write(`${JSON.stringify({
      jsonrpc: "2.0",
      method: "notifications/initialized",
      params: {},
    })}\n`);
    const listed = await request("tools/list");
    const names = (listed.tools || []).map((tool) => tool.name);
    for (const required of ["list_directory", "read_file", "search_files", "list_allowed_directories"]) {
      if (!names.includes(required)) throw new Error(`Missing MCP tool: ${required}`);
    }
    const access = await request("tools/call", {
      name: "list_allowed_directories",
      arguments: {},
    });
    const allowedText = (access.content || []).map((item) => item.text || "").join("\n");
    if (!allowedText.toLowerCase().includes(projectRoot.toLowerCase())) {
      throw new Error(`Unexpected MCP access scope: ${allowedText}`);
    }
    console.log(`MCP handshake: OK (${initialized.serverInfo.name} ${initialized.serverInfo.version})`);
    console.log(`Filesystem tools: ${names.length} available`);
    console.log(`Allowed directory: ${projectRoot}`);
  } finally {
    child.stdin.end();
    child.kill();
  }
}

main().catch((error) => {
  console.error(`Filesystem MCP check failed: ${error.message}`);
  process.exitCode = 1;
});
