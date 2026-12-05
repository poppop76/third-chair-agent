import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { MOCK_MEMORIES, MOCK_PENDING } from "../engine/mock";
import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 记忆手账。
 *
 * 两块：
 *   1. **待确认纸片** —— AI 提取出来、等你点头的（确认后才收进去）
 *   2. **已收入的手账记忆** —— 落盘了的（可移除）
 *
 * 文案照抄原型；数据来自设备域的 `/v1/observation` 与 `/v1/memory/list`。
 */
export default function MemoryScreen() {
  const [tab, setTab] = useState<"pending" | "kept">("pending");
  const [pending, setPending] = useState(MOCK_PENDING);
  const [kept, setKept] = useState(MOCK_MEMORIES);
  const [filter, setFilter] = useState("全部");

  const onKeep = (id: string) => {
    const item = pending.find((p) => p.id === id);
    setPending((v) => v.filter((p) => p.id !== id));
    if (item) setKept((v) => [{ ...item, id: `k${item.id}` }, ...v]);
  };

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.headRow}>
        <Text style={styles.title}>记忆手账</Text>
        <Sticker tone="blue" rotate={2}>
          仅你可见
        </Sticker>
      </View>

      {/* 待确认 */}
      <Paper tone="cream" torn elevation="md" style={styles.block}>
        <Tape style={styles.tape} />
        <Text style={styles.blockTitle}>待确认纸片（{pending.length}）</Text>
        <Text style={styles.blockSub}>确认后才会收入手账</Text>
        {pending.map((p) => (
          <Paper key={p.id} tone="yellow" elevation="sm" style={styles.paper}>
            <Text style={styles.paperTag}>
              {p.type} · {p.at}
            </Text>
            <Text style={styles.paperText}>{p.text}</Text>
            <View style={styles.paperBtns}>
              <PaperButton
                label="撕掉不留"
                tone="cream"
                onPress={() => setPending((v) => v.filter((x) => x.id !== p.id))}
              />
              <PaperButton
                label="收入手账"
                primary
                onPress={() => onKeep(p.id)}
              />
            </View>
          </Paper>
        ))}
        {pending.length === 0 ? (
          <Text style={styles.empty}>没有待确认的了。</Text>
        ) : null}
      </Paper>

      {/* 已收入 */}
      <View style={styles.block}>
        <Text style={styles.blockTitle}>已收入的手账记忆</Text>
        <View style={styles.chips}>
          {["全部", "生活习惯", "重要约定"].map((c) => (
            <Pressable key={c} onPress={() => setFilter(c)}>
              <View
                style={[
                  styles.chip,
                  shadow.sm,
                  {
                    backgroundColor:
                      filter === c ? colors.cardCoral : colors.creamCard,
                    transform: [{ rotate: `${filter === c ? -1 : 1}deg` }],
                  },
                ]}
              >
                <Text style={styles.chipText}>{c}</Text>
              </View>
            </Pressable>
          ))}
        </View>
        {kept
          .filter((m) => filter === "全部" || m.type === filter)
          .map((m) => (
            <Paper key={m.id} tone="cream" elevation="sm" style={styles.paper}>
              <View style={styles.keptHead}>
                <Text style={styles.paperTag}>
                  {m.type} · {m.at}
                </Text>
                <Pressable onPress={() => setKept((v) => v.filter((x) => x.id !== m.id))}>
                  <Text style={styles.remove}>移除</Text>
                </Pressable>
              </View>
              <Text style={styles.paperText}>{m.text}</Text>
            </Paper>
          ))}
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.kraftPaper },
  content: { padding: space.lg, gap: space.lg, paddingBottom: space.xxl },
  headRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  title: {
    fontSize: 30,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 4,
  },
  block: { gap: space.sm },
  tape: { top: -9, left: "32%" },
  blockTitle: { fontSize: 15, color: colors.inkCharcoal, fontWeight: "600" },
  blockSub: { fontSize: 11, color: colors.pencilGray, marginTop: -space.xs },
  paper: { gap: space.xs, marginTop: space.sm },
  paperTag: { fontSize: 10, color: colors.pencilGray },
  paperText: { fontSize: 13, color: colors.inkCharcoal, lineHeight: 20 },
  paperBtns: {
    flexDirection: "row",
    gap: space.sm,
    justifyContent: "flex-end",
    marginTop: space.xs,
  },
  keptHead: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  remove: { fontSize: 11, color: colors.pencilGray },
  chips: { flexDirection: "row", gap: space.sm, marginTop: space.xs },
  chip: {
    paddingHorizontal: space.md,
    paddingVertical: space.xs,
    borderRadius: radius.pill,
  },
  chipText: { fontSize: 12, color: colors.inkCharcoal },
  empty: { fontSize: 12, color: colors.pencilGray, marginTop: space.sm },
});
