// Load hook for the decluttering oracle (PLAN.md 5.2). Register it with `node --import`.
//
// The fork's template-engine.ts has `import { ... } from './types'`, which Node's type
// stripping cannot resolve (no extension, and the names are only types). This hook rewrites
// that one import to `import type { ... } from './types.ts'` in memory, so Node drops it. No
// file of the fork is modified or copied.
import { registerHooks } from 'node:module';

const TYPES_IMPORT = /import\s*\{([^}]*)\}\s*from\s*'\.\/types';/;

registerHooks({
  load(url, context, nextLoad) {
    const result = nextLoad(url, context);
    if (!url.endsWith('/template-engine.ts') || result.source == null) return result;
    const source = String(result.source);
    if (!TYPES_IMPORT.test(source)) {
      throw new Error("template-engine.ts no longer has the expected './types' import");
    }
    return {
      ...result,
      source: source.replace(TYPES_IMPORT, "import type {$1} from './types.ts';"),
    };
  },
});
