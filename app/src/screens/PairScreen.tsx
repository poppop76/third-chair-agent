import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Text, View } from "react-native";

import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 双人配对。
 *
 * **为什么是「印章密钥」而不是数字验证码**：
 *   码要**唯一、全用户不重复**、还不能被猜。
 *   这里用 31 个字符的字符集（去掉 0/O/1/I/L 这些容易看错的），
 *   服务端只存摘要（sha256("tc-invite:" + code)）——
 *   明文只在这一刻出现一次。
 *
 * 界面文案照抄原型，功能按项目：
 *   扫码 → 走 React Native 的相机权限 + 原生扫码；
 *   这里先把「输入对方的配对码」这条路径做通。
 */

/** 陪伴官的倾听风格（原型里的四个）。 */
const STYLES = [
  { key: "warm", label: "温柔接住" },
  { key: "soothe", label: "先安抚委屈" },
  { key: "clarify", label: "理清真实诉求" },
  { key: "humor", label: "轻声幽默" },
];

export default function PairScreen({ onDone }: { onDone: () => void }) {
  const [myCode] = useState("CHAIR-729");
  const [input, setInput] = useState("");
  const [style, setStyle] = useState("warm");
  const [qrMode, setQrMode] = useState(false);

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.headRow}>
        <Sticker tone="pink" rotate={-2}>
          ♥ 一对一专座
        </Sticker>
        <PaperButton label="← 返回" onPress={onDone} />
      </View>

      <View style={styles.titleRow}>
        <Text style={styles.title}>双人配对</Text>
        <Text style={styles.subtitle}>等待连接</Text>
        <Text style={styles.note}>
          连线后解锁双人悄悄话与约会地图
        </Text>
      </View>

      {/* 印章密钥 */}
      <Paper tone="cream" torn elevation="md" style={styles.card}>
        <Tape style={styles.tape} />
        <Text style={styles.cardTag}>NO. 0729 · 印章密钥</Text>
        <Text style={styles.cardTitle}>我的专属座位配对码</Text>
        <Text style={styles.cardLine}>将下方印章密钥发给对方入座</Text>
        <View style={styles.codeBox}>
          <Text style={styles.code}>{myCode}</Text>
        </View>
        <View style={styles.btnRow}>
          <PaperButton label="复制密钥" tone="yellow" />
          <PaperButton label="换一个" tone="cream" />
        </View>
      </Paper>

      {/* 扫码 */}
      <Paper tone="blue" torn elevation="sm" style={styles.card}>
        <Text style={styles.cardTag}>NO. 0729 · 扫码入座</Text>
        <Text style={styles.cardTitle}>面对面扫码入座</Text>
        <Text style={styles.cardLine}>点击二维码模拟扫一扫</Text>
        <Pressable style={styles.qr} onPress={() => setQrMode((v) => !v)}>
          <Text style={styles.qrText}>{qrMode ? "（摄像头已打开）" : "▣ ▣ ▣"}</Text>
        </Pressable>
        <Text style={styles.cardLine}>扫完自动填入对方座位密钥</Text>
      </Paper>

      {/* 输入对方的码 */}
      <Paper tone="yellow" elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>双人票据袋</Text>
        <Text style={styles.cardLine}>输入对方的配对码</Text>
        <View style={styles.codeBox}>
          <Text style={styles.codeSmall}>{input || "CHAIR-___"}</Text>
        </View>
        <PaperButton
          label="连接座位"
          primary
          rotate={-1}
          onPress={onDone}
          style={styles.submit}
        />
      </Paper>

      {/* 倾听风格 */}
      <View style={styles.styleBlock}>
        <Text style={styles.styleTitle}>选择陪伴官的倾听风格</Text>
        <View style={styles.styleGrid}>
          {STYLES.map((s) => {
            const on = s.key === style;
            return (
              <Pressable
                key={s.key}
                onPress={() => setStyle(s.key)}
                style={[
                  styles.styleChip,
                  shadow.sm,
                  {
                    backgroundColor: on ? colors.cardCoral : colors.creamCard,
                    transform: [{ rotate: `${on ? -1.4 : 1.2}deg` }],
                  },
                ]}
              >
                <Text style={styles.styleText}>{s.label}</Text>
              </Pressable>
            );
          })}
        </View>
      </View>

      <PaperButton
        label="完成配对 · 开始对话"
        primary
        onPress={onDone}
        style={styles.submit}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.kraftPaper },
  content: { padding: space.lg, gap: space.lg, paddingBottom: space.xxl },
  headRow: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
  },
  titleRow: { alignItems: "center", gap: space.xs },
  title: {
    fontSize: 30,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 4,
  },
  subtitle: { fontSize: 13, color: colors.pencilGray },
  note: { fontSize: 12, color: colors.pencilGray },
  card: { gap: space.xs },
  tape: { top: -9, left: "30%" },
  cardTag: { fontSize: 11, color: colors.pencilGray, marginTop: space.sm },
  cardTitle: { fontSize: 16, color: colors.inkCharcoal, fontWeight: "600" },
  cardLine: { fontSize: 12, color: colors.inkCharcoal, lineHeight: 19 },
  codeBox: {
    alignSelf: "stretch",
    backgroundColor: colors.kraftPaper,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: "rgba(58,58,58,0.25)",
    paddingVertical: space.md,
    alignItems: "center",
  },
  code: {
    fontSize: 26,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 3,
  },
  codeSmall: {
    fontSize: 20,
    color: colors.pencilGray,
    fontFamily: fonts.hand,
    letterSpacing: 3,
  },
  btnRow: { flexDirection: "row", gap: space.sm, marginTop: space.sm },
  qr: {
    alignSelf: "center",
    width: 132,
    height: 132,
    borderRadius: radius.md,
    backgroundColor: colors.kraftPaper,
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: "rgba(58,58,58,0.25)",
    alignItems: "center",
    justifyContent: "center",
    marginVertical: space.sm,
  },
  qrText: { fontSize: 22, color: colors.inkCharcoal },
  styleBlock: { gap: space.sm },
  styleTitle: { fontSize: 13, color: colors.inkCharcoal, fontWeight: "500" },
  styleGrid: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  styleChip: {
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.md,
  },
  styleText: { fontSize: 12, color: colors.inkCharcoal },
  submit: { alignSelf: "stretch", alignItems: "center" },
});
