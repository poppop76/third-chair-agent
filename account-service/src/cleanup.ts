// -*- coding: utf-8 -*-
// 定期清理。
//
// **「只投递不存储」「不留历史」不是靠自觉，是靠定期把行删掉。**
// 不删的话，行还在表里，就等于存了。
//
// 清什么：
//   · 过期的信箱件（relay_item）—— 提示/通知的 TTL 是分钟级
//   · 过期的实时位置（live_location）
//   · 过期的迁移包（migration_package）
//   · 过了窗口的限流计数（rate_limit）
//   · 过期没人理的共享请求 / 匹配码（状态改成 expired）
//
// 频率：一分钟。**不需要更勤**——这些东西的 TTL 本来就是分钟级，
// 差几十秒不影响任何东西。

import type { Pool } from "mysql2/promise";
import type { Logger } from "./log.ts";
import * as relay from "./repo/relay.ts";
import * as date from "./repo/date.ts";
import * as mig from "./repo/migration.ts";
import { purgeRateLimits } from "./repo/ratelimit.ts";

export interface CleanupDeps {
  pool: Pool;
  logger: Logger;
  /** 跑一轮（测试里手动调）。 */
  run: () => Promise<void>;
  /** 停掉。 */
  stop: () => void;
}

export function startCleanup(
  pool: Pool,
  logger: Logger,
  intervalSec = 60,
): CleanupDeps {
  let timer: NodeJS.Timeout | null = null;
  let running = false;

  const run = async (): Promise<void> => {
    // 上一轮还没跑完就跳过这一轮（别把库压垮）
    if (running) return;
    running = true;
    try {
      const relayRows = await relay.purgeRelayItems(pool);
      const liveRows = await date.purgeExpiredLiveLocations(pool);
      const migRows = await mig.purgeExpiredMigrationPackages(pool);
      const rateRows = await purgeRateLimits(pool);
      await pool.execute(
        `UPDATE share_request SET state = 'expired'
          WHERE state = 'pending' AND expires_at <= NOW(3)`,
      );
      await pool.execute(
        `UPDATE bind_request SET state = 'expired'
          WHERE state = 'issued' AND expires_at <= NOW(3)`,
      );
      logger.debug("cleanup.done", {
        relay: relayRows,
        live: liveRows,
        migration: migRows,
        rate: rateRows,
      });
    } catch (err) {
      logger.warn("cleanup.failed", { error: String(err) });
    } finally {
      running = false;
    }
  };

  if (intervalSec > 0) {
    timer = setInterval(() => {
      void run();
    }, intervalSec * 1000);
    // 别让这个定时器把进程钉住
    timer.unref?.();
  }

  return {
    pool,
    logger,
    run,
    stop: () => {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    },
  };
}
