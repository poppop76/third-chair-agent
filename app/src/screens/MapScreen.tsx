import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Switch, Text, View } from "react-native";

import { MOCK_TRIPS } from "../engine/mock";
import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 足迹地图。
 *
 * ## 为什么现在没有真地图
 *
 * 真地图要接高德 / 百度 / 腾讯的**地图 SDK**（不是定位 SDK）——
 * 那是三个闭源 AAR，各自带 .so，包体 +5MB 起步，
 * 而且三家的地图控件**不能共存于同一个 Activity**。
 *
 * 所以一期先做：
 *   - **行程段列表**（数据来自设备域的观察层，是真的）
 *   - 地图点位用**纸片占位**表达
 *   - 约会模式开关 + 「邀他同行」（真按钮，接设备域）
 *
 * 等「用哪家地图」这件事定下来（用户能自己配 key），
 * 再把地图控件按供应商接进来——那一层的抽象已经有了
 * （`android/thirdchair-location` 里的 MapProvider）。
 */
export default function MapScreen() {
  const [dateMode, setDateMode] = useState(false);

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.headRow}>
        <Text style={styles.title}>足迹地图</Text>
        <View style={styles.switchRow}>
          <Text style={styles.switchLabel}>约会模式：{dateMode ? "开" : "关"}</Text>
          <Switch
            value={dateMode}
            onValueChange={setDateMode}
            trackColor={{ true: colors.cardCoral }}
          />
        </View>
      </View>

      <View style={styles.chips}>
        {["全部", "约会心愿", "情绪打卡"].map((c, i) => (
          <Pressable key={c}>
            <View
              style={[
                styles.chip,
                shadow.sm,
                {
                  backgroundColor: i === 0 ? colors.cardCoral : colors.creamCard,
                  transform: [{ rotate: `${i % 2 ? 1.2 : -1}deg` }],
                },
              ]}
            >
              <Text style={styles.chipText}>{c}</Text>
            </View>
          </Pressable>
        ))}
      </View>

      {/* 行程段 */}
      <View style={styles.tripList}>
        <Text style={styles.listTitle}>全程 3.2km · 28min</Text>
        {MOCK_TRIPS.map((t, i) => (
          <Paper
            key={i}
            tone={i === 0 ? "pink" : "blue"}
            torn
            elevation="sm"
            rotate={i === 0 ? -1 : 1}
            style={styles.trip}
          >
            <Text style={styles.tripAt}>
              {t.at} · {t.km}km
            </Text>
            <Text style={styles.tripPlace}>{t.place}</Text>
            {t.note ? <Text style={styles.tripNote}>{t.note}</Text> : null}
          </Paper>
        ))}
      </View>

      {/* 地图占位 */}
      <Paper tone="cream" elevation="md" style={styles.mapBox}>
        <Tape style={styles.tape} />
        <View style={styles.pins}>
          <View style={[styles.pin, { backgroundColor: colors.cardPink }]} />
          <View style={[styles.pin, { backgroundColor: colors.cardBlue }]} />
          <View style={[styles.pin, { backgroundColor: colors.cardYellow }]} />
        </View>
        <View style={styles.mapControls}>
          <PaperButton label="+" />
          <PaperButton label="−" />
          <PaperButton label="◎" />
        </View>
        <Text style={styles.mapNote}>
          {dateMode
            ? "约会模式已开启 · 共享心动路线\n已自动串联 19:20 云南菜 → 20:05 银杏长椅 → 江边落日座"
            : "约会模式打开后，这里会显示你们走过的路线。"}
        </Text>
        {dateMode ? (
          <PaperButton label="邀他同行" primary style={styles.invite} />
        ) : null}
      </Paper>

      {/* 最近的约会 */}
      <Paper tone="yellow" torn elevation="sm" style={styles.card}>
        <Text style={styles.cardTitle}>街角云南菜小馆</Text>
        <Text style={styles.cardLine}>19:20 · 约会起点</Text>
        <Text style={styles.cardLine}>
          上次你说加班太累，想这周六一起去喝热乎乎的菌汤。
        </Text>
        <View style={styles.btnRow}>
          <PaperButton label="补记心情" tone="cream" />
          <PaperButton label="递给他一起去" primary />
        </View>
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
  switchRow: { flexDirection: "row", alignItems: "center", gap: space.sm },
  switchLabel: { fontSize: 12, color: colors.inkCharcoal },
  chips: { flexDirection: "row", gap: space.sm },
  chip: {
    paddingHorizontal: space.md,
    paddingVertical: space.xs,
    borderRadius: radius.pill,
  },
  chipText: { fontSize: 12, color: colors.inkCharcoal },
  tripList: { gap: space.sm },
  listTitle: { fontSize: 12, color: colors.pencilGray },
  trip: { gap: 2 },
  tripAt: { fontSize: 10, color: colors.pencilGray },
  tripPlace: { fontSize: 15, color: colors.inkCharcoal, fontWeight: "600" },
  tripNote: { fontSize: 12, color: colors.inkCharcoal, lineHeight: 19 },
  mapBox: { minHeight: 240, gap: space.sm },
  tape: { top: -9, left: "40%" },
  pins: { flexDirection: "row", gap: space.lg, justifyContent: "center" },
  pin: { width: 26, height: 26, borderRadius: 13 },
  mapControls: { flexDirection: "row", gap: space.sm },
  mapNote: { fontSize: 12, color: colors.inkCharcoal, lineHeight: 19 },
  invite: { alignSelf: "stretch", alignItems: "center" },
  card: { gap: space.xs },
  cardTitle: { fontSize: 15, color: colors.inkCharcoal, fontWeight: "600" },
  cardLine: { fontSize: 12, color: colors.inkCharcoal, lineHeight: 19 },
  btnRow: { flexDirection: "row", gap: space.sm, marginTop: space.sm },
});
