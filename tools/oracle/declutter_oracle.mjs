// Node oracle for decluttering parity (PLAN.md 5.2).
//
// Reads a JSON array of {template, variables} cases on stdin and writes a JSON array on stdout,
// one {ok: value} or {error: message} per case, in order. It runs the fork's real
// template-engine.ts from DECLUTTERING_SRC. Start it as
//   node --import <ts_types_hook.mjs url> declutter_oracle.mjs
// It makes no network connection and reads only DECLUTTERING_SRC/template-engine.ts and stdin.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const src = process.env.DECLUTTERING_SRC;
if (!src) {
  process.stderr.write('DECLUTTERING_SRC is not set\n');
  process.exit(2);
}
const { default: expand } = await import(pathToFileURL(join(src, 'template-engine.ts')).href);

const cases = JSON.parse(readFileSync(0, 'utf8'));
const results = cases.map(({ template, variables }) => {
  try {
    const value = expand(variables ?? undefined, template);
    if (value === undefined) return { error: 'expansion produced no value' };
    return { ok: value };
  } catch (error) {
    return { error: `${error?.name ?? 'Error'}: ${error?.message ?? error}` };
  }
});
process.stdout.write(JSON.stringify(results));
