const fs = require("node:fs");
const core = require("../../assets/watchlist-tools-core.js");
const {method, args} = JSON.parse(fs.readFileSync(0, "utf8"));
if (typeof core[method] !== "function") throw new Error("Unknown core method");
process.stdout.write(JSON.stringify(core[method](...args)));
