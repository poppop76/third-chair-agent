import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Switch, Text, View } from "react-native";

import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 我的手账。
 *
 * 三块（照原型）：
 *   1. **人**：我、对方、模型接入
 *   2. **隐私与权限开关**（5 项）——每一项都要接设备域，不能是死的
 *   3. **手账信息**：称呼、字体字号、导出备份、援助、注销
 *
 * ## 开关为什么不能是死的
 *
 * 每一项背后都有**真实的权限**：
 *   - 「位置与足迹地图授权」-> Android 运行时权限（前台/后台两段）
 *   - 「麦克风语音倾诉」-> RECORD_AUDIO
 *   - 「深夜情绪关怀提醒」-> 通知权限 + 时间窗
 *   - 「帮你递一句」转达 -> 设备域的开关（关掉就只留草稿）
 *   - 「面容 / 手账密码锁」-> 切后台自动上锁
 *
 * 这一轮先把界面做出来，开关的状态走本地 state；
 * 接设备域/原生权限是下一步（见 android/README.md）。
 */

type Toggle = {
  key: string;
  label: string;
  note: string;
  on: boolean;
};

const INITIAL: Toggle[] = [
  {
    key: "relay",
    label: "「帮你递一句」转达",
    note: "关闭后草稿仅留作练习",
    on: true,
  },
  {
    key: "location",
    label: "位置与足迹地图授权",
    note: "用于记录约会路线与打卡点",
    on: false,
  },
  {
    key: "mic",
    label: "麦克风语音倾诉",
    note: "语音转文字后仅存本机",
    on: false,
  },
  {
    key: "night",
    label: "深夜情绪关怀提醒",
    note: "22:30 后轻声询问是否需要倾诉",
    on: true,
  },
  {
    key: "lock",
    label: "面容 / 手账密码锁",
    note: "切出后台 30 秒自动上锁",
    on: false,
  },
];

export default function MeScreen() {
  const [toggles, setToggles] = useState(INITIAL);
  const [font, setFont] = useState("手写混排");
  const [size, setSize] = useState("标准");

  const flip = (key: string) =>
    setToggles((v) => v.map((t) => (t.key === key ? { ...t, on: !t.on } : t)));

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.headRow}>
        <Text style={styles.title}>我的手账</Text>
        <Sticker tone="cream" rotate={-2}>
          本地锁存 · 全部可调
        </Sticker>
      </View>

      {/* 人 */}
      <Paper tone="pink" torn elevation="md" style={styles.card}>
        <Tape style={styles.tape} />
        <Text style={styles.name}>小鹿</Text>
        <Text style={styles.nameSub}>林小鹿</Text>
        <Text style={styles.line}>已连线 · 128 天</Text>
        <View style={styles.divider} />
        <Text style={styles.partner}>阿屿</Text>
        <Text style={styles.line}>苏阿屿</Text>
      </Paper>

      {/* 模型接入 */}
      <Paper tone="cream" elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>模型 API 接入</Text>
        <Text style={styles.line}>DeepSeek-V3 · 已连通</Text>
        <View style={styles.chips}>
          {["DeepSeek-V3", "GPT-4o-mini", "Claude-3.5"].map((m, i) => (
            <View
              key={m}
              style={[
                styles.chip,
                shadow.sm,
                {
                  backgroundColor: i === 0 ? colors.cardCoral : colors.creamCard,
                  transform: [{ rotate: `${i % 2 ? 1.2 : -1}deg` }],
                },
              ]}
            >
              <Text style={styles.chipText}>{m}</Text>
            </View>
          ))}
        </View>
        <View style={styles.rowBetween}>
          <Text style={styles.line}>端侧离线</Text>
          <PaperButton label="测试连接" tone="cream" />
        </View>
      </Paper>

      {/* 隐私与权限 */}
      <Paper tone="blue" elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>隐私与权限开关</Text>
        <Text style={styles.line}>5 项可控</Text>
        {toggles.map((t) => (
          <View key={t.key} style={styles.toggleRow}>
            <View style={styles.toggleText}>
              <Text style={styles.toggleLabel}>{t.label}</Text>
              <Text style={styles.toggleNote}>{t.note}</Text>
            </View>
            <Switch
              value={t.on}
              onValueChange={() => flip(t.key)}
              trackColor={{ true: colors.cardCoral }}
            />
          </View>
        ))}
      </Paper>

      {/* 字体与字号 */}
      <Paper tone="yellow" elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>字体与手账字号</Text>
        <View style={styles.chips}>
          {["手写混排", "纯手写体", "极简清晰"].map((f) => (
            <Pressable key={f} onPress={() => setFont(f)}>
              <View
                style={[
                  styles.chip,
                  shadow.sm,
                  {
                    backgroundColor: font === f ? colors.cardCoral : colors.creamCard,
                    transform: [{ rotate: `${font === f ? -1 : 1}deg` }],
                  },
                ]}
              >
                <Text style={styles.chipText}>{f}</Text>
              </View>
            </Pressable>
          ))}
        </View>
        <Text style={styles.line}>手账字号大小</Text>
        <View style={styles.chips}>
          {["标准", "护眼大字"].map((f) => (
            <Pressable key={f} onPress={() => setSize(f)}>
              <View
                style={[
                  styles.chip,
                  shadow.sm,
                  {
                    backgroundColor: size === f ? colors.cardCoral : colors.creamCard,
                    transform: [{ rotate: `${size === f ? -1 : 1}deg` }],
                  },
                ]}
              >
                <Text style={styles.chipText}>{f}</Text>
              </View>
            </Pressable>
          ))}
        </View>
      </Paper>

      {/* 手账信息 */}
      <Paper tone="cream" elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>手账信息编辑</Text>
        <Text style={styles.line}>双方称呼</Text>
        <View style={styles.rowBetween}>
          <Text style={styles.line}>我的手账昵称</Text>
          <PaperButton label="切换昵称 · 林小鹿" tone="cream" />
        </View>
        <View style={styles.rowBetween}>
          <Text style={styles.line}>对方座位备注</Text>
          <PaperButton label="切换备注 · 苏阿屿" tone="cream" />
        </View>
        <View style={styles.rowBetween}>
          <Text style={styles.line}>导出手账备份</Text>
          <PaperButton label="导出" tone="yellow" />
        </View>
        <View style={styles.rowBetween}>
          <Text style={styles.line}>中止当前轮</Text>
          <PaperButton label="中止" tone="cream" />
        </View>
        <Text style={styles.help}>援助热线：400-161-9995</Text>
        <PaperButton
          label="撕掉并解除配对"
          tone="pink"
          rotate={-1}
          style={styles.danger}
        />
      </Paper>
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
  card: { gap: space.xs },
  tape: { top: -9, right: "24%" },
  cardTitle: { fontSize: 15, color: colors.inkCharcoal, fontWeight: "600" },
  name: {
    fontSize: 22,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 2,
  },
  nameSub: { fontSize: 12, color: colors.pencilGray },
  partner: { fontSize: 16, color: colors.inkCharcoal, fontWeight: "600" },
  line: { fontSize: 12, color: colors.inkCharcoal, lineHeight: 19 },
  divider: {
    height: 1,
    borderTopWidth: 1,
    borderStyle: "dashed",
    borderColor: "rgba(58,58,58,0.2)",
    marginVertical: space.xs,
  },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: space.sm },
  chip: {
    paddingHorizontal: space.md,
    paddingVertical: space.xs,
    borderRadius: radius.pill,
  },
  chipText: { fontSize: 12, color: colors.inkCharcoal },
  rowBetween: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginTop: space.xs,
  },
  toggleRow: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    marginTop: space.sm,
    gap: space.sm,
  },
  toggleText: { flex: 1 },
  toggleLabel: { fontSize: 13, color: colors.inkCharcoal },
  toggleNote: { fontSize: 11, color: colors.pencilGray },
  help: { fontSize: 11, color: colors.pencilGray, marginTop: space.sm },
  danger: { alignSelf: "stretch", alignItems: "center", marginTop: space.sm },
});
