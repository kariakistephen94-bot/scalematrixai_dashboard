// Looks again at every stored reply with the current "person or automated?" rules, and puts businesses that only ever sent an automated
// message back on their follow-up schedule. Safe to run any time; it never changes a genuine reply or an opt-out.
//   npm run recheck-replies
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadConfig } from '../src/config.js';
import { createContext } from '../src/server.js';
import { recheckReplies } from '../src/hooks.js';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
try { process.loadEnvFile(path.join(root, '.env')); } catch { /* rely on the environment */ }
const ctx = createContext(loadConfig());
const result = recheckReplies(ctx);
console.log(`Checked ${result.checked} replies. ${result.reclassified} were automated.`);
for (const lead of result.restored) {
  console.log(`  Back on the schedule: ${lead.name} (next follow-up ${lead.nextFollowupAt ? new Date(lead.nextFollowupAt).toISOString() : 'none left'})`);
}
