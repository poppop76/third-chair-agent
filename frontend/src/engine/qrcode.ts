/**
 * 真·二维码编码器（零依赖）。
 *
 * ## 为什么自己写
 *
 * 开源项目要的是「用户装上就能用」，不能因为一个二维码就去拉一个
 * npm 依赖。而且这个二维码**不依赖网络**——配对的时候两台手机可能
 * 一个有网一个没网。
 *
 * ## 之前那个是假的
 *
 * 原型里画的是一张**手绘的示意 SVG**——看着像二维码，扫不出来。
 * 那个不能留着：扫码配对是真功能，扫不出东西等于没有。
 *
 * ## 实现的范围
 *
 *   模式    字节模式（byte）——配对链接是 ASCII，够用
 *   版本    1 ~ 10（1~10 号版本在纠错等级 M 下能放 62~213 字节）
 *   纠错    L / M / Q / H
 *
 * 超出版本 1~10 的内容会**明确报错**而不是悄悄生成一张扫不出来的图
 * —— 静默失败比报错糟得多。
 *
 * ## 算法
 *
 * 标准流程：
 *   1. 数据编码（模式指示符 + 长度 + 字节 + 结束符 + 填充）
 *   2. 分块 + 里德-所罗门纠错码
 *   3. 交织
 *   4. 铺模块（定位图形 / 校正图形 / 定时图形 / 数据区 Z 字形）
 *   5. 8 种掩码全试一遍，按罚分挑最好的
 *   6. 写格式信息（版本信息从 7 号开始）
 *
 * 参考 ISO/IEC 18004。
 */

// --------------------------------------------------------------------------
// 码表
// --------------------------------------------------------------------------

/** 纠错等级。数字是格式信息里用的那两位。 */
export type EcLevel = "L" | "M" | "Q" | "H";

/** 每个版本的总码字���（数据 + 纠错）。 */
const TOTAL_CODEWORDS = [
  0, 26, 44, 70, 100, 134, 172, 196, 242, 292, 346,
];

/** 每个版本每个纠错等级的**数据码字**数。 */
const DATA_CODEWORDS: Record<EcLevel, number[]> = {
  //        v1  v2  v3  v4   v5   v6   v7   v8   v9   v10
  L: [0, 19, 34, 55, 80, 108, 136, 156, 194, 232, 274],
  M: [0, 16, 28, 44, 64, 86, 108, 124, 154, 182, 216],
  Q: [0, 13, 22, 34, 48, 62, 76, 88, 110, 132, 154],
  H: [0, 9, 16, 26, 36, 46, 60, 66, 86, 100, 122],
};

/** 每个版本每个纠错等级的**每块**纠错码字数。 */
const EC_PER_BLOCK: Record<EcLevel, number[]> = {
  L: [0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18],
  M: [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26],
  Q: [0, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24],
  H: [0, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28],
};

/** 校正图形（对准图形）的中心坐标。1 号版本没有。 */
const ALIGN_POS: number[][] = [
  [], [], [6, 18], [6, 22], [6, 26], [6, 30],
  [6, 34], [6, 22, 38], [6, 24, 42], [6, 26, 46], [6, 28, 50],
];

/** 格式信息里纠错等级的「字符」。 */
const EC_FORMAT_BITS: Record<EcLevel, number> = { L: 1, M: 0, Q: 3, H: 2 };

// --------------------------------------------------------------------------
// 伽罗华域 GF(256)
// --------------------------------------------------------------------------

const EXP = new Uint8Array(512);
const LOG = new Uint8Array(256);

(() => {
  let x = 1;
  for (let i = 0; i < 255; i++) {
    EXP[i] = x;
    LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d; // 本原多项式 x^8+x^4+x^3+x^2+1
  }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255]!;
})();

function gfMul(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  return EXP[LOG[a]! + LOG[b]!]!;
}

/**
 * 里德-所罗门纠错码。
 *
 * ## 约定：全部按**降幂**排列
 *
 *   数据码字：第一个字节是**最高次**项的系数
 *   生成多项式：g[0] 是最高次项（=1，单项式）
 *   纠错码字：降幂
 *
 * ## 为什么这件事不能搞错
 *
 * 纠错码算错了，数据那边看着**完全正常**——
 * 自己读回来也是对的（自己的解码器按同样的错约定读）。
 * 但**别人的解码器**做不了纠错，整张码就废了，
 * 而且报的是「扫不出来」，跟纠错码一点关系都没有。
 *
 * 所以这个约定必须跟标准一致，不能自己另发明一套。
 *
 * @param data   数据码字（降幂）
 * @param ecLen  要生成多少个纠错码字
 */
function rsEncode(data: number[], ecLen: number): number[] {
  const gen = reedSolomonGenerator(ecLen);
  // 余式寄存器，降幂，长度 = ecLen
  const result = new Array<number>(ecLen).fill(0);
  for (const b of data) {
    const factor = (b ^ result[0]!) & 0xff;
    // 整体左移一位（高位丢掉，低位补 0）
    result.shift();
    result.push(0);
    for (let i = 0; i < ecLen; i++) {
      result[i] = result[i]! ^ gfMul(gen[i]!, factor);
    }
  }
  return result;
}

/**
 * 生成多项式的除数部分，**降幂**排列，长度 = degree。
 *
 * ## 这里的两个坑
 *
 * 1. **最高次项是 1，不入数组。**
 *    标准里的 g(x) = x^n + …，那个 x^n 的系数是 1（首一）。
 *    做除法的时候它只是「商」的一部分，不进余式寄存器——
 *    所以数组里放的是 g 的**低 n 个系数**。
 *
 * 2. **乘 (x + α^i) 时两项的位置不能搞反**：
 *      × x     -> 系数**升一阶**（new[j+1] = old[j]）
 *      × α^i   -> 系数**原地**乘（new[j] = old[j]·α^i）
 *    写反了会得到一个「反过来」的多项式——
 *    最高次项变成 α^(n-1) 而不是 1。
 *    这种错误**自己读回来是对的**（数据那部分完全没问题），
 *    但别人的解码器做不了纠错，整张码就废了。
 */
function reedSolomonGenerator(degree: number): number[] {
  // 升幂：poly[0] 是常数项，poly[degree] 是最高次项（=1）
  let poly = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array<number>(poly.length + 1).fill(0);
    for (let j = 0; j < poly.length; j++) {
      // × α^i（系数原地乘）
      next[j] = next[j]! ^ gfMul(poly[j]!, EXP[i]!);
      // × x（系数升一阶）
      next[j + 1] = next[j + 1]! ^ poly[j]!;
    }
    poly = next;
  }
  // 降幂，并去掉最高次那个 1
  return poly.slice().reverse().slice(1);
}

// --------------------------------------------------------------------------
// 数据编码
// --------------------------------------------------------------------------

/** 把文本编成比特串（0/1）。 */
class BitBuffer {
  private bits: number[] = [];

  put(value: number, length: number): void {
    for (let i = length - 1; i >= 0; i--) {
      this.bits.push((value >>> i) & 1);
    }
  }

  get length(): number {
    return this.bits.length;
  }

  toBytes(): number[] {
    const out: number[] = [];
    for (let i = 0; i < this.bits.length; i += 8) {
      let b = 0;
      for (let j = 0; j < 8; j++) {
        b = (b << 1) | (this.bits[i + j] ?? 0);
      }
      out.push(b);
    }
    return out;
  }
}

/** 文本 -> UTF-8 字节。 */
function toUtf8(text: string): number[] {
  const out: number[] = [];
  for (const ch of text) {
    let cp = ch.codePointAt(0)!;
    if (cp < 0x80) {
      out.push(cp);
    } else if (cp < 0x800) {
      out.push(0xc0 | (cp >> 6), 0x80 | (cp & 0x3f));
    } else if (cp < 0x10000) {
      out.push(0xe0 | (cp >> 12), 0x80 | ((cp >> 6) & 0x3f), 0x80 | (cp & 0x3f));
    } else {
      out.push(
        0xf0 | (cp >> 18),
        0x80 | ((cp >> 12) & 0x3f),
        0x80 | ((cp >> 6) & 0x3f),
        0x80 | (cp & 0x3f),
      );
    }
  }
  return out;
}

/** 某个版本+等级能装多少字节。 */
function capacityBytes(version: number, ec: EcLevel): number {
  const dataCodewords = DATA_CODEWORDS[ec][version]!;
  const headerBits = 4 + (version < 10 ? 8 : 16);
  return Math.floor((dataCodewords * 8 - headerBits) / 8);
}

/** 挑一个装得下的版本（越小越好）。 */
function pickVersion(byteLen: number, ec: EcLevel): number {
  for (let v = 1; v <= 10; v++) {
    if (byteLen <= capacityBytes(v, ec)) return v;
  }
  throw new Error(
    `内容太长（${byteLen} 字节），这个二维码编码器最多支持 10 号版本` +
      `（纠错等级 ${ec} 下最多 ${capacityBytes(10, ec)} 字节）。`,
  );
}

/**
 * 数据 -> 纠错前的码字流。
 *
 * 流程：模式指示符 + 长度 + 数据 + 结束符 + 补齐 + 填充字节。
 */
function buildCodewords(text: string, version: number, ec: EcLevel): number[] {
  const bytes = toUtf8(text);
  const dataCodewords = DATA_CODEWORDS[ec][version]!;
  const buf = new BitBuffer();
  buf.put(0b0100, 4); // 字节模式
  buf.put(bytes.length, version < 10 ? 8 : 16);
  for (const b of bytes) buf.put(b, 8);

  // 结束符：最多 4 个 0
  const capacityBits = dataCodewords * 8;
  const terminator = Math.min(4, capacityBits - buf.length);
  buf.put(0, terminator);
  // 补齐到字节边界
  while (buf.length % 8 !== 0) buf.put(0, 1);

  const out = buf.toBytes();
  // 填充字节 0xEC / 0x11 交替
  const pads = [0xec, 0x11];
  let i = 0;
  while (out.length < dataCodewords) {
    out.push(pads[i % 2]!);
    i++;
  }
  return out;
}

/**
 * 分块 -> 算纠错 -> 交织。
 *
 * 「短块」和「长块」差一个码字（长块多一个数据码字），
 * 交织时先放所有块的第 0 个码字，再放第 1 个……长块最后多放一个。
 */
function interleave(codewords: number[], version: number, ec: EcLevel): number[] {
  const total = TOTAL_CODEWORDS[version]!;
  const dataCodewords = DATA_CODEWORDS[ec][version]!;
  const ecPerBlock = EC_PER_BLOCK[ec][version]!;
  const numBlocks = (total - dataCodewords) / ecPerBlock;
  const shortLen = Math.floor(dataCodewords / numBlocks);
  const numLong = dataCodewords % numBlocks;
  const numShort = numBlocks - numLong;

  // 切块
  const blocks: number[][] = [];
  let p = 0;
  for (let i = 0; i < numBlocks; i++) {
    const len = i < numShort ? shortLen : shortLen + 1;
    const block = codewords.slice(p, p + len);
    p += len;
    blocks.push([...block, ...rsEncode(block, ecPerBlock)]);
  }

  // 交织。
  //
  // **数据码字和纠错码字是分开交织的**：
  //   先把各块的第 0 个数据码字挨个放出来，再放第 1 个……
  //   数据放完了，再同样地交织纠错码字。
  //
  // 之前写成一个大循环（还带一个「短块到 shortLen 就跳过」的判断），
  // 结果**纠错码字整个被跳过了**——
  // 码字流少了 7 个字节，扫出来是空的，而且**不报任何错**。
  const out: number[] = [];
  const maxDataLen = Math.max(...blocks.map((b) => b.length - ecPerBlock));
  for (let i = 0; i < maxDataLen; i++) {
    for (const b of blocks) {
      if (i < b.length - ecPerBlock) out.push(b[i]!);
    }
  }
  for (let i = 0; i < ecPerBlock; i++) {
    for (const b of blocks) {
      out.push(b[b.length - ecPerBlock + i]!);
    }
  }
  return out;
}

// --------------------------------------------------------------------------
// 铺模块
// --------------------------------------------------------------------------

/** 二维码矩阵。modules[row][col]，true = 黑。 */
export interface QrMatrix {
  size: number;
  modules: boolean[][];
}

function newMatrix(size: number): boolean[][] {
  return Array.from({ length: size }, () => new Array<boolean>(size).fill(false));
}

/** 在矩阵上放一个 8x8 的定位图形（左上角）。 */
function placeFinder(m: boolean[][], row: number, col: number, size: number): void {
  for (let r = -1; r <= 7; r++) {
    for (let c = -1; c <= 7; c++) {
      const rr = row + r;
      const cc = col + c;
      if (rr < 0 || rr >= size || cc < 0 || cc >= size) continue;
      const inner = r >= 0 && r <= 6 && c >= 0 && c <= 6;
      const on =
        inner &&
        ((r === 0 || r === 6 || c === 0 || c === 6) ||
          (r >= 2 && r <= 4 && c >= 2 && c <= 4));
      m[rr]![cc] = on;
    }
  }
}

/** 放校正图形（5x5）。 */
function placeAlignment(m: boolean[][], row: number, col: number, size: number): void {
  for (let r = -2; r <= 2; r++) {
    for (let c = -2; c <= 2; c++) {
      const rr = row + r;
      const cc = col + c;
      if (rr < 0 || rr >= size || cc < 0 || cc >= size) continue;
      const on = Math.max(Math.abs(r), Math.abs(c)) !== 1;
      m[rr]![cc] = on;
    }
  }
}

/** 放定时图形（第 6 行/列）。 */
function placeTiming(m: boolean[][], size: number): void {
  for (let i = 8; i < size - 8; i++) {
    const on = i % 2 === 0;
    m[6]![i] = on;
    m[i]![6] = on;
  }
}

/** 保留区：这些位置不能放数据（要放功能图形）。 */
function buildFunctionMask(version: number, size: number): boolean[][] {
  const reserved = Array.from({ length: size }, () => new Array<boolean>(size).fill(false));
  const mark = (r: number, c: number) => {
    if (r >= 0 && r < size && c >= 0 && c < size) reserved[r]![c] = true;
  };
  // 三个定位图形 + 分隔符
  for (const [r, c] of [[0, 0], [0, size - 7], [size - 7, 0]]) {
    for (let dr = -1; dr <= 7; dr++) {
      for (let dc = -1; dc <= 7; dc++) mark(r + dr, c + dc);
    }
  }
  // 定时图形
  for (let i = 0; i < size; i++) {
    mark(6, i);
    mark(i, 6);
  }
  // 校正图形
  const pos = ALIGN_POS[version]!;
  for (const r of pos) {
    for (const c of pos) {
      // 跟三个定位图形重叠的那些不用再放
      const nearFinder =
        (r === 6 && c === 6) ||
        (r === 6 && c === size - 7) ||
        (r === size - 7 && c === 6);
      if (nearFinder) continue;
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) mark(r + dr, c + dc);
      }
    }
  }
  // 格式信息区
  for (let i = 0; i < 9; i++) {
    mark(8, i);
    mark(i, 8);
  }
  for (let i = 0; i < 8; i++) {
    mark(8, size - 1 - i);
    mark(size - 1 - i, 8);
  }
  // 固定的黑模块
  mark(size - 8, 8);
  // 版本信息区（7 号版本起）
  if (version >= 7) {
    for (let i = 0; i < 6; i++) {
      for (let j = 0; j < 3; j++) {
        mark(i, size - 11 + j);
        mark(size - 11 + j, i);
      }
    }
  }
  return reserved;
}

/** 掩码公式。 */
function maskAt(mask: number, r: number, c: number): boolean {
  switch (mask) {
    case 0: return (r + c) % 2 === 0;
    case 1: return r % 2 === 0;
    case 2: return c % 3 === 0;
    case 3: return (r + c) % 3 === 0;
    case 4: return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    case 7: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
    default: return false;
  }
}

/** 把码字铺进数据区（Z 字形）。 */
function placeData(
  m: boolean[][],
  reserved: boolean[][],
  codewords: number[],
  mask: number,
): void {
  const size = m.length;
  let bitIndex = 0;
  let upward = true;
  for (let right = size - 1; right >= 1; right -= 2) {
    // 第 6 列是定时图形，往右挪一格
    if (right === 6) right = 5;
    for (let vert = 0; vert < size; vert++) {
      const row = upward ? size - 1 - vert : vert;
      for (let k = 0; k < 2; k++) {
        const col = right - k;
        if (reserved[row]![col]!) continue;
        let bit = 0;
        if (bitIndex < codewords.length * 8) {
          bit = (codewords[bitIndex >>> 3]! >>> (7 - (bitIndex & 7))) & 1;
          bitIndex++;
        }
        const inverted = maskAt(mask, row, col);
        m[row]![col] = inverted ? !bit : bit === 1;
      }
    }
    upward = !upward;
  }
}

/** 罚分：挑掩码用。数字越小越好。 */
function penalty(m: boolean[][]): number {
  const size = m.length;
  let score = 0;

  // 规则 1：同色连续 5 个以上，每多一个 +1
  const runScore = (line: boolean[]) => {
    let s = 0;
    let run = 1;
    for (let i = 1; i < line.length; i++) {
      if (line[i] === line[i - 1]) {
        run++;
      } else {
        if (run >= 5) s += run - 2;
        run = 1;
      }
    }
    if (run >= 5) s += run - 2;
    return s;
  };
  for (let r = 0; r < size; r++) score += runScore(m[r]!);
  for (let c = 0; c < size; c++) {
    score += runScore(m.map((row) => row[c]!));
  }

  // 规则 2：2x2 同色块
  for (let r = 0; r < size - 1; r++) {
    for (let c = 0; c < size - 1; c++) {
      const v = m[r]![c]!;
      if (v === m[r]![c + 1]! && v === m[r + 1]![c]! && v === m[r + 1]![c + 1]!) {
        score += 3;
      }
    }
  }

  // 规则 3：1:1:3:1:1 图案（前后有 4 个浅色）
  const pattern = [true, false, true, true, true, false, true];
  const hasPattern = (line: boolean[], at: number): boolean => {
    for (let i = 0; i < 7; i++) {
      if (line[at + i] !== pattern[i]) return false;
    }
    const before = line.slice(Math.max(0, at - 4), at);
    const after = line.slice(at + 7, at + 11);
    const lightBefore = before.length === 4 && before.every((v) => !v);
    const lightAfter = after.length === 4 && after.every((v) => !v);
    return lightBefore || lightAfter;
  };
  for (let r = 0; r < size; r++) {
    for (let c = 0; c + 7 <= size; c++) {
      if (hasPattern(m[r]!, c)) score += 40;
    }
  }
  for (let c = 0; c < size; c++) {
    const col = m.map((row) => row[c]!);
    for (let r = 0; r + 7 <= size; r++) {
      if (hasPattern(col, r)) score += 40;
    }
  }

  // 规则 4：黑白比例偏离 50%
  let dark = 0;
  for (const row of m) for (const v of row) if (v) dark++;
  const percent = (dark * 100) / (size * size);
  score += Math.floor(Math.abs(percent - 50) / 5) * 10;
  return score;
}

/** BCH(15,5) —— 格式信息。 */
function formatInfoBits(ec: EcLevel, mask: number): number {
  const data = (EC_FORMAT_BITS[ec] << 3) | mask;
  let rem = data;
  for (let i = 0; i < 10; i++) {
    rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
  }
  return ((data << 10) | rem) ^ 0x5412;
}

/** BCH(18,6) —— 版本信息。 */
function versionInfoBits(version: number): number {
  let rem = version;
  for (let i = 0; i < 12; i++) {
    rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
  }
  return (version << 12) | rem;
}

/**
 * 写格式信息（15 位，两处）。
 *
 * ## 位置很容易写反
 *
 * 格式信息有两份拷贝，位置都是**横竖混着**的：
 *
 *   左上（绕着定位图形走）  bit0..5 -> (8, 0..5)
 *                           bit6   -> (8, 7)
 *                           bit7   -> (8, 8)
 *                           bit8   -> (7, 8)
 *                           bit9..14 -> (14-i, 8)
 *
 *   右上 + 左下            bit0..7 -> (size-1-i, 8)
 *                           bit8..14 -> (8, size-15+i)
 *
 * 写反了的话**图形看着还挺像**（就是几行几列的差别），
 * 但扫出来是空的——而且没有任何报错。
 */
function placeFormatInfo(m: boolean[][], ec: EcLevel, mask: number, size: number): void {
  const bits = formatInfoBits(ec, mask);

  // **沿路径是「高位在前」**：路径上的第 0 个位置放的是最高位。
  //
  // 这个反了的话图形看着还挺像（差几行几列），
  // 但扫出来是空的——而且没有任何报错。
  const path1: [number, number][] = [];
  for (let i = 0; i <= 5; i++) path1.push([8, i]);
  path1.push([8, 7], [8, 8], [7, 8]);
  for (let i = 9; i < 15; i++) path1.push([14 - i, 8]);

  const path2: [number, number][] = [];
  for (let i = 0; i < 8; i++) path2.push([size - 1 - i, 8]);
  for (let i = 8; i < 15; i++) path2.push([8, size - 15 + i]);

  // **两份拷贝各自从 0 数**——
  // 之前写成一个循环里数，���二份的位号就错了 15 位，
  // 移位还溢出了（`>>> -1` 在 JS 里等于 `>>> 31`）。
  // 结果：第二份格式信息是乱的，扫出来是空的，而且**不报错**。
  const write = (path: [number, number][]) => {
    path.forEach(([r, c], p) => {
      m[r]![c] = ((bits >>> (14 - p)) & 1) === 1;
    });
  };
  write(path1);
  write(path2);

  // 固定的黑模块（永远是黑的）
  m[size - 8]![8] = true;
}

/** 写版本信息（7 号版本起，两处）。 */
function placeVersionInfo(m: boolean[][], version: number, size: number): void {
  if (version < 7) return;
  const bits = versionInfoBits(version);
  for (let i = 0; i < 18; i++) {
    const on = ((bits >>> i) & 1) === 1;
    const r = Math.floor(i / 3);
    const c = size - 11 + (i % 3);
    m[r]![c] = on;
    m[c]![r] = on;
  }
}

/**
 * 把文本编成二维码矩阵。
 *
 * @param text  要编码的内容（配对链接）
 * @param ec   纠错等级，默认 M
 */
export function encodeQr(
  text: string,
  ec: EcLevel = "M",
  /** 指定掩码（不给就自己挑最好的）。测试用。 */
  forceMask?: number,
): QrMatrix {
  if (!text) throw new Error("二维码内容不能为空");
  const bytes = toUtf8(text);
  const version = pickVersion(bytes.length, ec);
  const size = version * 4 + 17;

  const codewords = interleave(buildCodewords(text, version, ec), version, ec);
  const reserved = buildFunctionMask(version, size);

  // 8 种掩码全试一遍，挑罚分最低的
  let best: boolean[][] | null = null;
  let bestScore = Infinity;
  let bestMask = 0;
  const masks = forceMask === undefined ? [0, 1, 2, 3, 4, 5, 6, 7] : [forceMask];
  for (const mask of masks) {
    const m = newMatrix(size);
    placeFinder(m, 0, 0, size);
    placeFinder(m, 0, size - 7, size);
    placeFinder(m, size - 7, 0, size);
    placeTiming(m, size);
    const pos = ALIGN_POS[version]!;
    for (const r of pos) {
      for (const c of pos) {
        const nearFinder =
          (r === 6 && c === 6) ||
          (r === 6 && c === size - 7) ||
          (r === size - 7 && c === 6);
        if (nearFinder) continue;
        placeAlignment(m, r, c, size);
      }
    }
    placeData(m, reserved, codewords, mask);
    placeFormatInfo(m, ec, mask, size);
    placeVersionInfo(m, version, size);
    const s = penalty(m);
    if (s < bestScore) {
      bestScore = s;
      best = m;
      bestMask = mask;
    }
  }
  return { size, modules: best!, mask: bestMask } as QrMatrix;
}

/**
 * 矩阵 -> SVG 路径字符串。
 *
 * 一个 path 画完（不是几百个 rect）——省 DOM，也好缩放。
 */
export function qrToPath(matrix: QrMatrix): string {
  const parts: string[] = [];
  for (let r = 0; r < matrix.size; r++) {
    for (let c = 0; c < matrix.size; c++) {
      if (matrix.modules[r]![c]) parts.push(`M${c} ${r}h1v1h-1z`);
    }
  }
  return parts.join("");
}
