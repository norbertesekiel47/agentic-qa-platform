// Prints a password's hash as Medusa's emailpass provider stores it: scrypt-kdf's
// format, in base64. The salt is fixed, so every build makes the same hash. Ours,
// not upstream.
const { createHash, createHmac, scryptSync } = require("node:crypto")

const password = process.argv[2]
if (!password) throw new Error("usage: node password-hash.js <password>")

// The provider's defaults (@medusajs/auth-emailpass).
const [logN, r, p] = [15, 8, 1]
const salt = Buffer.alloc(32, "medusa-bench-fixture-salt")

const key = scryptSync(password, salt, 64, { N: 2 ** logN, r, p, maxmem: 64 * 1024 * 1024 })
const params = Buffer.alloc(16)
params.write("scrypt")
params.writeUInt8(logN, 7)
params.writeUInt32BE(r, 8)
params.writeUInt32BE(p, 12)
const head = Buffer.concat([params, salt])
const checksum = createHash("sha256").update(head).digest().subarray(0, 16)
const signed = Buffer.concat([head, checksum])
const signature = createHmac("sha256", key.subarray(32)).update(signed).digest()
console.log(Buffer.concat([signed, signature]).toString("base64"))
