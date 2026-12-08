// -*- coding: utf-8 -*-
/**
 * 二维码编码器的测试。
 *
 * ## 为什么用「渲染成图 + 真的扫一遍」来测
 *
 * 二维码的失败方式很特别：
 * **图形看着完全正常**，但扫不出来。
 *
 * 之前手绘的那张示意 SVG 就是这样——看着像二维码，一扫是空的。
 * 所以光比对矩阵的形状没用，必须**真的扫一遍**：
 *   1. 把矩阵渲染成 PNG；
 *   2. 用 jsQR（一个独立的解码器）去扫；
 *   3. 解出来的内容必须和原文一模一样。
 *
 * 用**另一个实现**来扫，是这里的关键——
 * 拿自己的解码器验自己，等于没验。
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import jsQR from "jsqr";
import { PNG } from "pngjs";

import { encodeQr, qrToPath } from "../src/engine/qrcode.ts";

/** 矩阵 -> PNG 字节（放大一点，扫的时候稳）。 */
function toPng(
  matrix: { size: number; modules: boolean[][] },
  scale = 8,
  quiet = 4,
): Buffer {
  const dim = (matrix.size + quiet * 2) * scale;
  const png = new PNG({ width: dim, height: dim });
  for (let y = 0; y < dim; y++) {
    for (let x = 0; x < dim; x++) {
      const mx = Math.floor(x / scale) - quiet;
      const my = Math.floor(y / scale) - quiet;
      const black =
        mx >= 0 && my >= 0 && mx < matrix.size && my < matrix.size &&
        matrix.modules[my]![mx];
      const idx = (dim * y + x) << 2;
      const v = black ? 0 : 255;
      png.data[idx] = v;
      png.data[idx + 1] = v;
      png.data[idx + 2] = v;
      png.data[idx + 3] = 255;
    }
  }
  return PNG.sync.write(png);
}

/** 扫一遍，返回解出来的内容（扫不出来返回 null）。 */
function scan(matrix: { size: number; modules: boolean[][] }): string | null {
  const png = PNG.sync.read(toPng(matrix));
  const code = jsQR(
    new Uint8ClampedArray(png.data),
    png.width,
    png.height,
  );
  return code ? code.data : null;
}

const CASES: [string, string][] = [
  ["L", "HELLO"],
  ["M", "https://chair.example/p/83VEFX2J"],
  ["M", "https://chair.example/p?code=83VEFX2J&v=1"],
  ["M", "第三把椅子"],
  ["L", "a".repeat(60)],
  ["L", "b".repeat(150)],
  ["M", "0123456789".repeat(9)],
  ["M", JSON.stringify({ code: "ABC123", kind: "pair", t: 1736300000 })],
];

for (const [ec, text] of CASES) {
  test(`二维码：${ec} 等级 / ${text.length} 字符 —— 扫得出来，内容也对`, () => {
    const matrix = encodeQr(text, ec as "L" | "M" | "Q" | "H");
    const got = scan(matrix);
    assert.notEqual(got, null, "扫不出来");
    assert.equal(got, text, "解出来的内容不对");
  });
}

test("二维码：太长的内容要**明说**，不能画一张假的", () => {
  assert.throws(
    () => encodeQr("x".repeat(400), "H"),
    /太长/,
    "超长的内容应该报错，而不是悄悄生成一张扫不出来的图",
  );
});

test("二维码：路径只有一个 d，一次画完（不是几百个 rect）", () => {
  const matrix = encodeQr("hello", "M");
  const path = qrToPath(matrix);
  assert.ok(path.startsWith("M"), "路径应该从 M 开始");
  assert.ok(path.includes("h1v1h-1z"), "应该是紧凑的方块路径");
  assert.ok(path.split("M").length < 1000, "路径不该太长");
});
