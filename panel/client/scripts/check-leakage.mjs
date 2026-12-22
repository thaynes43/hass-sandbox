import { Buffer } from 'node:buffer'
import { execFileSync } from 'node:child_process'
import { lstatSync, readdirSync, readFileSync, realpathSync } from 'node:fs'
import { extname, join, relative } from 'node:path'

// This is a bounded regression check. It recognizes common plaintext formats and
// direct uses of credential names. It cannot follow runtime values or detect
// arbitrary encoding, indirect logging, or every kind of credential.
const tokenOwner = '(?:(?:ha|hass|home[-_]?assistant|panel)[-_]?)?'
const tokenKind = '(?:(?:access|refresh|id|auth|api|bearer|session|long[-_]?lived(?:[-_]?access)?)[-_]?)?'
const credentialKey = `(?:${tokenOwner}${tokenKind}token|pass(?:word|wd)|(?:client[-_]?)?secret|(?:api|secret)[-_]?key|authorization|auth[-_]?headers?|credentials?|webhook[-_]?id)`
const urlKey = `(?:${credentialKey}|auth|code|key|signature|sig)`
const credentialName = new RegExp(String.raw`\b${credentialKey}\b`, 'i')
const credentialLiteral = new RegExp(String.raw`\b${credentialKey}\b["']?\s*[:=]\s*["'\x60][^\s"'\x60]{4}`, 'i')
const tokenFormat = /\b(?:gh[pousr]_[a-z\d]{36}|github_pat_[a-z\d_]{22,}|sk-proj-[a-z\d_-]{20,}|eyJ[a-z\d_-]{8,}\.[a-z\d_-]{8,}\.[a-z\d_-]{8,})\b|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----/i
const urlCredential = new RegExp(String.raw`[?&#](?:amp;)?${urlKey}=[^&#\s"'\x60<>]+`, 'i')
const urlUserInfo = /(?:(?:https?|wss?):)?\/\/[^/?#\s@"'`<>]+@[^/?#\s"'`<>]+/i
const webhookPath = /\/api\/webhook\/[^/?#\s"'`<>]+/i
const urlParameterWrite = new RegExp(String.raw`\bsearchParams\s*\.\s*(?:set|append)\s*\(\s*["'\x60]${urlKey}["'\x60]\s*,`, 'i')
const consoleMethod = '(?:debug|error|info|log|table|trace|warn|dir|assert)'
// Simple calls, including multiline arguments and one level of nested parentheses.
const consoleCall = new RegExp(String.raw`\bconsole\s*(?:\.\s*${consoleMethod}\b|\[\s*["']${consoleMethod}["']\s*\])\s*\(((?:[^()]|\([^()]*\))*)\)`, 'g')

// A scheme name followed by ordinary UI copy (such as "Basic controls")
// is not enough evidence. Look for encoded user info or a token-like value.
function hasAuthorizationValue(content) {
  for (const [, scheme, value] of content.matchAll(/\b(Basic|Bearer)\s+([a-z\d._~+/-]{8,}={0,2})/gi)) {
    if (scheme.toLowerCase() === 'basic') {
      if (Buffer.from(value, 'base64').includes(58)) return true // user:password
    } else {
      const candidate = value.replace(/[.~-]+$/, '')
      if (candidate.length >= 20 || /[\d+/=_]/.test(candidate)) return true
    }
  }
  return false
}

function hasSensitiveLog(content) {
  for (const [, args] of content.matchAll(consoleCall)) {
    if (credentialName.test(args)) return true
  }
  return false
}

function inspectFiles(directory, names, isCode) {
  const findings = { credentialLiterals: 0, sensitiveUrls: 0, sensitiveLogging: 0 }
  let hasIndex = false
  let hasCode = false
  for (const name of names) {
    const file = join(directory, name)
    // Check before opening, including symlinks in components of a tracked path.
    if (realpathSync(file) !== file || !lstatSync(file).isFile()) throw new Error('Unexpected input type')
    const content = readFileSync(file, 'utf8')
    const nonempty = content.trim().length > 0
    hasIndex ||= name === 'index.html' && nonempty
    hasCode ||= isCode(name) && nonempty

    if (credentialLiteral.test(content) || tokenFormat.test(content) || hasAuthorizationValue(content)) findings.credentialLiterals++
    if (urlCredential.test(content) || urlUserInfo.test(content) || webhookPath.test(content) || urlParameterWrite.test(content)) {
      findings.sensitiveUrls++
    }
    if (hasSensitiveLog(content)) findings.sensitiveLogging++
  }
  if (!hasIndex || !hasCode) throw new Error('Expected index and client code')
  return { files: names.length, findings }
}

function trackedSource(directory) {
  const prefix = 'panel/client/'
  const names = execFileSync('git', ['ls-files', '--full-name', '-z', '--', 'index.html', 'src/'], {
    cwd: directory,
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'ignore'],
  }).split('\0').filter(Boolean)
  if (names.some((name) => !name.startsWith(prefix))) throw new Error('Unexpected source root')
  return names.map((name) => name.slice(prefix.length))
}

function builtFiles(directory) {
  if (!lstatSync(directory).isDirectory()) throw new Error('Unexpected bundle root')
  return readdirSync(directory, { recursive: true, withFileTypes: true })
    .filter((entry) => !entry.isDirectory())
    .map((entry) => relative(directory, join(entry.parentPath, entry.name)))
}

export function checkLeakage(directory, output = 'dist') {
  let source
  try {
    directory = realpathSync(directory)
    source = inspectFiles(directory, trackedSource(directory), (name) => /\.(?:ts|js|svelte)$/.test(name))
  } catch {
    return { error: 'source input incomplete' }
  }

  try {
    const dist = join(directory, output)
    const bundle = inspectFiles(dist, builtFiles(dist), (name) => extname(name) === '.js')
    return { source, bundle }
  } catch {
    return { error: 'bundle input incomplete' }
  }
}
