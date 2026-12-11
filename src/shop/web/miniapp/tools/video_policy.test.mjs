// Тест политики вытеснения видео (без браузера):
//   node --experimental-strip-types --test tools/video_policy.test.mjs
import test from "node:test";
import assert from "node:assert/strict";

import { MAX_ACTIVE_VIDEOS, chooseEviction } from "../src/lib/videoPolicy.ts";

test("пока активных меньше лимита — никого не вытесняем", () => {
  const active = [{ id: "a", lastUsed: 1 }];
  assert.equal(chooseEviction(active, "b"), null);
});

test("при переполнении вытесняется самый давний", () => {
  const active = [
    { id: "old", lastUsed: 1 },
    { id: "new", lastUsed: 5 },
  ];
  assert.equal(MAX_ACTIVE_VIDEOS, 2);
  assert.equal(chooseEviction(active, "third"), "old");
});

test("новый ролик никогда не вытесняется сам себя", () => {
  const active = [
    { id: "a", lastUsed: 10 },
    { id: "b", lastUsed: 20 },
    { id: "c", lastUsed: 30 },
  ];
  assert.equal(chooseEviction(active, "c"), "a");
});

test("порядок LRU: свайп вперёд-назад не дёргает только что смотренное", () => {
  // Пользователь: смотрел a (t=1), потом b (t=2).
  // Возвращается к a (t=3) — теперь давний b, его и вытесняем под c.
  const active = [
    { id: "a", lastUsed: 3 },
    { id: "b", lastUsed: 2 },
  ];
  assert.equal(chooseEviction(active, "c"), "b");
});

test("при равных отметках выбор стабилен (первый по списку)", () => {
  const active = [
    { id: "a", lastUsed: 1 },
    { id: "b", lastUsed: 1 },
  ];
  assert.equal(chooseEviction(active, "c"), "a");
});
