// MAX/Teens: разбор данных запуска из фрагмента URL (#WebAppData=...).
//   node --experimental-strip-types --test tools/host_hash.test.mjs
import test from "node:test";
import assert from "node:assert/strict";

import { maxInitDataFromHash } from "../src/lib/maxLaunch.ts";

test("извлекает WebAppData из фрагмента MAX", () => {
  const init = "user=%7B%22id%22%3A1%7D&auth_date=1&hash=abc";
  const hash = `#WebAppData=${encodeURIComponent(init)}&WebAppPlatform=web&WebAppVersion=26.2.8`;
  assert.equal(maxInitDataFromHash(hash), init);
});

test("пустой/чужой фрагмент — пустая строка", () => {
  assert.equal(maxInitDataFromHash(""), "");
  assert.equal(maxInitDataFromHash("#WebAppPlatform=web"), "");
  assert.equal(maxInitDataFromHash("#tgWebAppData=abc"), "");
});

test("не ломается на битом фрагменте", () => {
  assert.equal(typeof maxInitDataFromHash("#%%%"), "string");
});
