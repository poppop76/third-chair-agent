import React, { useState } from "react";
import { Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from "react-native";

import { colors, fonts, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape } from "../ui";

/**
 * 登录 / 注册。
 *
 * **文案照抄原型**，但行为按项目改：
 *  - 手机号 + 密码（**没有短信验证码**——用户明确说过不做）
 *  - 「忘记密码？」走**恢复码 + 人工申诉**（见 docs/backend-architecture.md）
 *  - 「填入演示账号」只在开发模式下出现
 */
export default function LoginScreen({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [phone, setPhone] = useState("");
  const [password, setPassword] = useState("");
  const [nickname, setNickname] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [showPass, setShowPass] = useState(false);

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.content}>
      <View style={styles.headRow}>
        <Sticker tone="blue" rotate={2}>
          端侧保护
        </Sticker>
        <PaperButton label="← 返回" onPress={onDone} />
      </View>

      <View style={styles.titleRow}>
        <Text style={styles.title}>登录入座</Text>
        <Text style={styles.subtitle}>第三把椅子正在等你</Text>
        <Text style={styles.quote}>「今天也辛苦啦，先坐下来喘口气」</Text>
      </View>

      <View style={styles.tabs}>
        {(["login", "register"] as const).map((m) => (
          <Pressable
            key={m}
            style={[
              styles.tab,
              shadow.sm,
              {
                backgroundColor:
                  mode === m ? colors.cardCoral : colors.creamCard,
                transform: [{ rotate: `${m === "login" ? -1.2 : 1.2}deg` }],
              },
            ]}
            onPress={() => setMode(m)}
          >
            <Text style={styles.tabText}>
              {m === "login" ? "密码登录" : "新用户注册"}
            </Text>
          </Pressable>
        ))}
      </View>

      <Paper tone="cream" torn elevation="md" style={styles.card}>
        <Tape style={styles.tape} />
        <Text style={styles.fieldLabel}>手机号</Text>
        <TextInput
          style={styles.input}
          value={phone}
          onChangeText={setPhone}
          keyboardType="phone-pad"
          placeholder="11 位手机号"
          placeholderTextColor="#A79C86"
        />

        {mode === "register" ? (
          <>
            <Text style={styles.fieldLabel}>手账昵称</Text>
            <TextInput
              style={styles.input}
              value={nickname}
              onChangeText={setNickname}
              placeholder="对方会看到的名字"
              placeholderTextColor="#A79C86"
            />
          </>
        ) : null}

        <Text style={styles.fieldLabel}>登录密码</Text>
        <View style={styles.passRow}>
          <TextInput
            style={[styles.input, styles.passInput]}
            value={password}
            onChangeText={setPassword}
            secureTextEntry={!showPass}
            placeholder="至少 8 位"
            placeholderTextColor="#A79C86"
          />
          <Pressable onPress={() => setShowPass((v) => !v)}>
            <Text style={styles.showPass}>{showPass ? "隐藏" : "显示"}</Text>
          </Pressable>
        </View>

        <View style={styles.agreeRow}>
          <Switch
            value={agreed}
            onValueChange={setAgreed}
            trackColor={{ true: colors.cardCoral }}
          />
          <Text style={styles.agreeText}>同意私密边界公约</Text>
        </View>

        <Pressable>
          <Text style={styles.forgot}>忘记密码？</Text>
        </Pressable>

        <PaperButton
          label={mode === "login" ? "登录并进入配对" : "注册并进入配对"}
          primary
          disabled={!agreed || phone.length < 6 || password.length < 6}
          onPress={onDone}
          style={styles.submit}
        />
      </Paper>

      <View style={styles.notes}>
        {[
          "端侧本地锁存",
          "原话不经第三方中转，对方永不可见",
          "可随时注销",
          "一键撕掉本地与云端记录，不留痕迹",
        ].map((t, i) => (
          <View key={i} style={styles.noteRow}>
            <Text style={styles.noteDot}>·</Text>
            <Text style={styles.noteText}>{t}</Text>
          </View>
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
  quote: { fontSize: 12, color: colors.pencilGray, fontStyle: "italic" },
  tabs: { flexDirection: "row", gap: space.sm, justifyContent: "center" },
  tab: {
    paddingHorizontal: space.lg,
    paddingVertical: space.sm,
    borderRadius: radius.md,
  },
  tabText: { fontSize: 13, color: colors.inkCharcoal, fontWeight: "500" },
  card: { gap: space.sm },
  tape: { top: -9, right: "18%" },
  fieldLabel: { fontSize: 11, color: colors.pencilGray, marginTop: space.xs },
  input: {
    backgroundColor: colors.kraftPaper,
    borderRadius: radius.md,
    borderWidth: 1,
    borderStyle: "dashed",
    borderColor: "rgba(58,58,58,0.22)",
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    fontSize: 14,
    color: colors.inkCharcoal,
  },
  passRow: { flexDirection: "row", alignItems: "center", gap: space.sm },
  passInput: { flex: 1 },
  showPass: { fontSize: 12, color: colors.pencilGray },
  agreeRow: { flexDirection: "row", alignItems: "center", gap: space.sm, marginTop: space.sm },
  agreeText: { fontSize: 12, color: colors.inkCharcoal },
  forgot: { fontSize: 12, color: colors.pencilGray, textAlign: "right" },
  submit: { alignSelf: "stretch", alignItems: "center", marginTop: space.sm },
  notes: { gap: space.xs },
  noteRow: { flexDirection: "row", gap: space.sm },
  noteDot: { fontSize: 14, color: colors.pencilGray },
  noteText: { fontSize: 12, color: colors.pencilGray },
});
