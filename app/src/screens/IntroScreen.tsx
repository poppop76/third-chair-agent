import React, { useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 产品介绍 —— 原型的 4 页导览。
 *
 * **文案照抄原型**（它是这个产品的第一句话），
 * 但按钮的行为按项目改：原型的「先逛逛对话桌」是演示态，
 * 这里接到「先看看聊天页长什么样」。
 */

const PAGES = [
  {
    tag: "亮点 01 · 私密态",
    title: "本地私密手账锁",
    lines: [
      "所有牢骚与委屈只留在你的本机",
      "已锁存",
      "原话永远不会给对方看到。",
      "没有已读压力，也没有被审视的风险。",
    ],
    tone: "cream" as const,
  },
  {
    tag: "亮点 02 · 润色递话",
    title: "把带刺的话调成听得进去的话",
    lines: [
      "原话：「都十点半了你只回个睡了，到底有没有在乎我？」",
      "点击试着调柔 ↻",
      "把带刺的情绪调成听得进去的话",
      "经你亲手确认，才会递到对方椅子上。",
    ],
    tone: "yellow" as const,
  },
  {
    tag: "亮点 03 · 记忆足迹",
    title: "约会足迹地图",
    lines: [
      "和解长椅 · 云南菜",
      "可确认记忆库",
      "重要约定 · 习惯",
      "把每次沟通收进共同手账本",
    ],
    tone: "pink" as const,
  },
  {
    tag: "亮点 04 · 吵架不隔夜契约",
    title: "原话只留你这边，递出去的只有想念",
    lines: ["双人约会路线", "★", "一键切入约会模式，攒下每段心动足迹"],
    tone: "blue" as const,
  },
];

export default function IntroScreen({
  onEnter,
  onSkip,
}: {
  onEnter: () => void;
  onSkip: () => void;
}) {
  const [page, setPage] = useState(0);
  const p = PAGES[page];

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.topRow}>
        <Sticker tone="pink" rotate={-3}>
          ♥ 情侣专属手账
        </Sticker>
        <Text style={styles.hint}>点击手账翻页查看</Text>
      </View>

      <View style={styles.titleRow}>
        <Text style={styles.title}>第三把椅子</Text>
        <Text style={styles.subtitle}>
          「把带刺的情绪先说给它听，再把温柔递给最爱的你 ♥」
        </Text>
      </View>

      <Paper tone={p.tone} torn elevation="md" style={styles.card}>
        <Tape style={styles.tape} />
        <Text style={styles.pageTag}>{p.tag}</Text>
        <Text style={styles.cardTitle}>{p.title}</Text>
        {p.lines.map((line, i) => (
          <Text key={i} style={styles.cardLine}>
            {line}
          </Text>
        ))}
      </Paper>

      <View style={styles.pager}>
        <Text style={styles.pagerText}>
          {page + 1} / {PAGES.length} 页 · 活页手账导览
        </Text>
        <View style={styles.pagerBtns}>
          <PaperButton
            label="‹ 上一页"
            disabled={page === 0}
            onPress={() => setPage((v) => Math.max(0, v - 1))}
          />
          <PaperButton
            label="下一页 ›"
            tone="yellow"
            disabled={page === PAGES.length - 1}
            onPress={() => setPage((v) => Math.min(PAGES.length - 1, v + 1))}
          />
        </View>
      </View>

      <View style={styles.actions}>
        <PaperButton
          label="开始入座 · 登录或注册"
          primary
          rotate={-1}
          onPress={onEnter}
          style={styles.full}
        />
        <PaperButton label="直接扫码配对" tone="blue" onPress={onSkip} />
        <PaperButton label="先逛逛对话桌" tone="cream" onPress={onSkip} />
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.kraftPaper },
  content: { padding: space.lg, gap: space.lg, paddingBottom: space.xxl },
  topRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
  hint: { fontSize: 11, color: colors.pencilGray },
  titleRow: { alignItems: "center", gap: space.sm, marginTop: space.md },
  title: {
    fontSize: 34,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 6,
  },
  subtitle: {
    fontSize: 13,
    color: colors.pencilGray,
    textAlign: "center",
    lineHeight: 20,
  },
  card: { minHeight: 190, gap: space.sm },
  tape: { top: -10, left: "42%" },
  pageTag: { fontSize: 11, color: colors.pencilGray, marginTop: space.sm },
  cardTitle: { fontSize: 19, color: colors.inkCharcoal, fontWeight: "600" },
  cardLine: { fontSize: 13, color: colors.inkCharcoal, lineHeight: 21 },
  pager: { gap: space.sm },
  pagerText: { fontSize: 12, color: colors.pencilGray, textAlign: "center" },
  pagerBtns: { flexDirection: "row", justifyContent: "space-between" },
  actions: { gap: space.sm, alignItems: "flex-start" },
  full: { alignSelf: "stretch", alignItems: "center" },
});
