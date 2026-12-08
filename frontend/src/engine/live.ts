/**
 * 实时位置（约会模式用）。
 *
 * ## 为什么单独一个文件
 *
 * 位置上传走**账号域**（中转站），不走设备域——
 * 位置要给**对方**看，而对方在另一台设备上。
 *
 * ## 隐私
 *
 * 坐标会被**服务端降精度**（默认保留 3 位小数，约 100 米）。
 * 对方看到的是「他在公司附近」，不是「他在 XX 路 23 号」。
 * 降精度是服务端做的，不指望客户端自觉。
 *
 * ## 有效期很短
 *
 * 默认 120 秒就过期。而且**只留最新一条**——
 * 轨迹在结构上就存不下来。
 */
import { callAccount } from "./account";

export type LivePosition = {
  lat: number;
  lng: number;
  accuracy?: number;
  at: string;
};

export type LivePositionView = {
  peer?: { account_id?: string; name?: string };
  position?: LivePosition;
  expires_at?: string;
  /** 这一条已经过期（对方没上报新的了）。 */
  stale?: boolean;
};

/**
 * 上传我的当前位置。
 *
 * **必须有开着的约会窗口**，否则服务端回 privacy。
 * 失败不报错——约会模式没开的时候本来就传不了。
 */
export async function uploadMyPosition(pos: LivePosition): Promise<boolean> {
  const r = await callAccount("/v1/live-location", {
    method: "PUT",
    body: {
      lat: pos.lat,
      lng: pos.lng,
      accuracy: pos.accuracy ?? 0,
      at: pos.at,
    },
  });
  return r.ok;
}

/**
 * 取对方的当前位置。
 *
 * 同样要求在约会窗口里。不在窗口里就取不到（返回 null）。
 */
export async function fetchPeerPosition(
  peerAccountId: string,
): Promise<LivePositionView | null> {
  if (!peerAccountId) return null;
  const r = await callAccount(
    `/v1/live-location?peer_account_id=${encodeURIComponent(peerAccountId)}`,
  );
  if (!r.ok) return null;
  return (r.data ?? null) as LivePositionView | null;
}
