import assert from "node:assert/strict";
import { test } from "node:test";
import { shortenPlace } from "../src/engine/place.ts";

test("地名：砍掉省和市，留下降区往下（手机上一行放不下）", () => {
  assert.equal(
    shortenPlace("浙江省宁波市江北区甬江街道压赛堰107号楼法治亭"),
    "江北区甬江街道压赛堰107号…",
  );
  // 市也要砍（「北京市朝阳区建国路」->「朝阳区建国路」）
  assert.equal(shortenPlace("北京市朝阳区建国路"), "朝阳区建国路");
  assert.equal(shortenPlace(""), "");
});

test("地名：本来就短的不动", () => {
  assert.equal(shortenPlace("天一广场"), "天一广场");
});
