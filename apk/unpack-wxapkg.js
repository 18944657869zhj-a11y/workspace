// wxapkg unpacker — Android/WMPF plain format
// header: [0]=0xBE, [1..4]=?, [5..8]=indexLen(BE), [9..12]=bodyLen(BE), [13]=0xED
// index@14: nameLen(BE u32), name, offset(BE u32), size(BE u32) ... repeated
const fs = require("fs");
const path = require("path");

function unpack(file, outDir) {
  const b = fs.readFileSync(file);
  if (b[0] !== 0xbe || b[13] !== 0xed) throw new Error("bad header " + file);
  const indexLen = b.readUInt32BE(5);
  const bodyLen = b.readUInt32BE(9);
  const bodyStart = 14 + indexLen;
  if (bodyStart + bodyLen !== b.length) throw new Error("size mismatch " + file);

  // 14..17: entry count (BE u32); entries start at 18
  const declared = b.readUInt32BE(14);
  let p = 18;
  const entries = [];
  while (p < bodyStart) {
    const nameLen = b.readUInt32BE(p); p += 4;
    const name = b.toString("utf8", p, p + nameLen); p += nameLen;
    const off = b.readUInt32BE(p); p += 4;
    const size = b.readUInt32BE(p); p += 4;
    entries.push({ name, off, size });
  }
  for (const e of entries) {
    const abs = e.off; // offsets are absolute from file start in this format
    if (abs + e.size > b.length) throw new Error("out of range " + e.name);
    const target = path.join(outDir, e.name.replace(/^\/+/, ""));
    fs.mkdirSync(path.dirname(target), { recursive: true });
    fs.writeFileSync(target, b.slice(abs, abs + e.size));
  }
  return entries.length;
}

const root = process.argv[2];
const outRoot = process.argv[3];
const files = fs.readdirSync(root).filter((f) => f.endsWith(".wxapkg"));
let total = 0;
for (const f of files) {
  const tag = (f.match(/\((.+?)\)\.wxapkg/) || [, "unknown"])[1].replace(/%/g, "_");
  const out = path.join(outRoot, tag);
  const n = unpack(path.join(root, f), out);
  total += n;
  console.log(`${f}  ->  ${tag}  (${n} files)`);
}
console.log("total entries:", total);
