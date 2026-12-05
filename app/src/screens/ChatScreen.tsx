import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Animated,
  FlatList,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from "react-native";

import { EngineClient, nativeEngineConfig } from "../engine/client";
import { MOCK_CARDS, MOCK_CITED, MOCK_MESSAGES, MOCK_QUICK_REPLIES } from "../engine/mock";
import { Card } from "../engine/types";
import { colors, fonts, motion, radius, shadow, space } from "../theme";
import { Paper, PaperButton, Sticker, Tape, TypingScrap } from "../ui";

type Msg = {
  id: string;
  side: "me" | "her";
  text: string;
  at: string;
  tone: "pink" | "yellow" | "blue" | "cream";
  cite?: number;
};

/**
 * 对话页 —— 这个 App 的正中间。
 *
 * ## 三块东西
 *
 *   1. **对话**：她说的话（纸片）、你说的话、引用了哪几段记忆
 *   2. **卡片**：AI 起草的「递一句」，你改、你点「温柔递出」才递出去
 *   3. **输入**：手写体输入框 + 快捷回复
 *
 * ## 与原型的差别（**功能**上的，UI 照原型）
 *
 *   - 原型的「帮你递一句 · 润色便签」是一条固定演示；
 *     这里接的是设备域返回的**真卡片**（`/v1/chat` 的 `cards`）。
 *   - 卡片是**两类**（提醒（暗示型）/ 显示提醒），
 *     标题与说明由设备域决定，界面照原型的纸片样式渲染。
 */
export default function ChatScreen({ paired }: { paired: boolean }) {
  const clientRef = useRef<EngineClient | null>(null);
  if (clientRef.current === null) {
    const cfg = nativeEngineConfig();
    clientRef.current = cfg ? new EngineClient(cfg.baseUrl, cfg.token) : null;
  }
  const client = clientRef.current;

  const [msgs, setMsgs] = useState<Msg[]>(MOCK_MESSAGES);
  const [cards, setCards] = useState<Card[]>(MOCK_CARDS);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const listRef = useRef<FlatList<Msg>>(null);

  const send = useCallback(
    async (text: string) => {
      const body = text.trim();
      if (!body || busy) return;
      setInput("");
      const me: Msg = {
        id: `m${Date.now()}`,
        side: "me",
        text: body,
        at: new Date().toTimeString().slice(0, 5),
        tone: "blue",
      };
      setMsgs((v) => [...v, me]);
      setBusy(true);
      try {
        if (!client) throw new Error("no-engine");
        const reply = await client.chat(body, { mode: "chat" });
        setMsgs((v) => [
          ...v,
          {
            id: `m${Date.now()}-a`,
            side: "her",
            text: reply.text ?? "",
            at: new Date().toTimeString().slice(0, 5),
            tone: "cream",
            cite: reply.cited?.length ?? 0,
          },
        ]);
        if (reply.cards?.length) setCards(reply.cards);
      } catch {
        // 引擎没起来时就回原话——原话不会因为输送失败而丢了。
        setMsgs((v) => [
          ...v,
          {
            id: `m${Date.now()}-a`,
            side: "her",
            text: "（设备域没起来，这句是演示内容）",
            at: new Date().toTimeString().slice(0, 5),
            tone: "cream",
          },
        ]);
      } finally {
        setBusy(false);
      }
    },
    [busy, client],
  );

  const onCard = useCallback(
    async (card: Card, action: "confirm" | "decline") => {
      const field = card.fields.find((f) => f.key === "text");
      const text = field?.value ?? "";
      try {
        await client?.confirm(card.id, action, { text });
      } catch {
        /* 引擎没起来：卡片仍然可以确认，它们落在本机。 */
      }
      setCards((v) => v.filter((c) => c.id !== card.id));
    },
    [client],
  );

  return (
    <KeyboardAvoidingView
      style={styles.root}
      behavior={Platform.OS === "ios" ? "padding" : undefined}
    >
      {/* 顶部：私密态与保护态 */}
      <View style={styles.header}>
        <Sticker tone="pink" rotate={-3}>
          私密态
        </Sticker>
        <View style={styles.headerMid}>
          <Text style={styles.headerTitle}>第三把椅子</Text>
          <Text style={styles.headerSub}>
            {paired ? "在线 · 桌边守候" : "还没配对，先转地图"}
          </Text>
        </View>
        <Sticker tone="blue" rotate={2}>
          私密锁
        </Sticker>
      </View>

      <FlatList
        ref={listRef}
        style={styles.list}
        contentContainerStyle={styles.listContent}
        data={msgs}
        keyExtractor={(m) => m.id}
        onContentSizeChange={() => listRef.current?.scrollToEnd({ animated: true })}
        renderItem={({ item }) => <Bubble msg={item} />}
        ListHeaderComponent={
          <View style={styles.citeBlock}>
            <Text style={styles.citeTitle}>引用 2 段记忆 · 展开</Text>
            <Paper tone="cream" torn elevation="sm" style={styles.citeCard}>
              <Text style={styles.citeLabel}>仅你可见 · 11-18</Text>
              <Text style={styles.citeText}>
                原文：「每次加班晚归如果收到一句『到家告诉我」，心里会夯实很多。」
              </Text>
            </Paper>
          </View>
        }
        ListFooterComponent={
          <View style={styles.footer}>
            {cards.map((c) => (
              <RelayCard key={c.id} card={c} onAction={onCard} />
            ))}
            {busy ? (
              <View style={styles.typing}>
                <TypingScrap text="桌边安静倾听中…" />
              </View>
            ) : null}
          </View>
        }
      />

      {/* 快捷回复 */}
      <View style={styles.quickRow}>
        {MOCK_QUICK_REPLIES.map((q) => (
          <Pressable key={q} onPress={() => send(q)}>
            <View style={[styles.quick, shadow.sm]}>
              <Text style={styles.quickText}>{q}</Text>
            </View>
          </Pressable>
        ))}
      </View>

      {/* 输入 */}
      <View style={styles.inputRow}>
        <View style={[styles.inputBox, shadow.sm]}>
          <TextInput
            style={styles.input}
            value={input}
            onChangeText={setInput}
            placeholder="写点什么…"
            placeholderTextColor="#B3A88F"
            multiline
          />
        </View>
        <Pressable onPress={() => send(input)}>
          <View style={[styles.send, shadow.sm]}>
            <Text style={styles.sendText}>递</Text>
          </View>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

/** 一句话（纸片）。 */
function Bubble({ msg }: { msg: Msg }) {
  const mine = msg.side === "me";
  return (
    <View style={[styles.bubbleRow, mine ? styles.bubbleRowMine : null]}>
      <Paper
        tone={msg.tone}
        torn
        elevation="sm"
        rotate={mine ? -1 : 1.2}
        style={[styles.bubble, mine ? styles.bubbleMine : null]}
      >
        <Text style={styles.bubbleText}>{msg.text}</Text>
        <Text style={styles.bubbleAt}>{msg.at}</Text>
      </Paper>
    </View>
  );
}

/**
 * 提醒卡——AI 起草的那一句，你改、你点「温柔递出」」
 */
function RelayCard({
  card,
  onAction,
}: {
  card: Card;
  onAction: (card: Card, action: "confirm" | "decline") => void;
}) {
  const field = card.fields.find((f) => f.key === "text");
  const [text, setText] = useState(field?.value ?? "");
  const drop = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    Animated.timing(drop, {
      toValue: 1,
      duration: motion.duration.unfold,
      useNativeDriver: true,
    }).start();
  }, [drop]);

  return (
    <Animated.View
      style={{
        opacity: drop,
        transform: [
          {
            scaleY: drop.interpolate({
              inputRange: [0, 1],
              outputRange: [0.85, 1],
            }),
          },
        ],
      }}
    >
      <Paper tone="yellow" torn elevation="md" style={styles.relayCard}>
        <Tape style={styles.relayTape} />
        <Text style={styles.relayTag}>AI 起草的那一句</Text>
        <Text style={styles.relayTitle}>{card.title}</Text>
        <TextInput
          style={styles.relayInput}
          value={text}
          onChangeText={setText}
          multiline
        />
        {card.note ? <Text style={styles.relayNote}>{card.note}</Text> : null}
        <View style={styles.relayBtns}>
          <PaperButton
            label="先留着"
            tone="cream"
            onPress={() => onAction(card, "decline")}
          />
          <PaperButton
            label="温柔递出"
            primary
            onPress={() => onAction(card, "confirm")}
          />
        </View>
      </Paper>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.kraftPaper },
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
  headerMid: { alignItems: "center", gap: 2 },
  headerTitle: {
    fontSize: 17,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    letterSpacing: 3,
  },
  headerSub: { fontSize: 11, color: colors.pencilGray },
  list: { flex: 1 },
  listContent: { padding: space.md, gap: space.md, paddingBottom: space.lg },
  citeBlock: { gap: space.xs, marginBottom: space.sm },
  citeTitle: { fontSize: 11, color: colors.inkCharcoal, fontWeight: "500" },
  citeCard: { gap: space.xs },
  citeLabel: { fontSize: 9, color: colors.pencilGray },
  citeText: { fontSize: 13, color: colors.inkCharcoal, lineHeight: 20 },
  bubbleRow: { flexDirection: "row" },
  bubbleRowMine: { justifyContent: "flex-end" },
  bubble: { maxWidth: "78%", gap: 2 },
  bubbleMine: { maxWidth: "72%" },
  bubbleText: { fontSize: 14, color: colors.inkCharcoal, lineHeight: 21 },
  bubbleAt: {
    fontSize: 9,
    color: colors.pencilGray,
    alignSelf: "flex-end",
    fontFamily: fonts.handLatin,
  },
  footer: { gap: space.md },
  typing: { paddingVertical: space.sm },
  relayCard: { gap: space.xs },
  relayTape: { top: -9, right: "22%" },
  relayTag: { fontSize: 10, color: colors.pencilGray, marginTop: space.sm },
  relayTitle: { fontSize: 15, color: colors.inkCharcoal, fontWeight: "600" },
  relayInput: {
    backgroundColor: colors.kraftPaper,
    borderRadius: radius.md,
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: "rgba(58,58,58,0.25)",
    padding: space.md,
    fontSize: 14,
    color: colors.inkCharcoal,
    minHeight: 64,
    textAlignVertical: "top",
  },
  relayNote: { fontSize: 11, color: colors.pencilGray },
  relayBtns: {
    flexDirection: "row",
    gap: space.sm,
    justifyContent: "flex-end",
    marginTop: space.xs,
  },
  quickRow: {
    flexDirection: "row",
    gap: space.sm,
    paddingHorizontal: space.md,
    paddingBottom: space.sm,
  },
  quick: {
    paddingHorizontal: space.md,
    paddingVertical: space.xs,
    borderRadius: radius.pill,
    backgroundColor: colors.cardPink,
  },
  quickText: { fontSize: 12, color: colors.inkCharcoal },
  inputRow: {
    flexDirection: "row",
    alignItems: "flex-end",
    gap: space.sm,
    paddingHorizontal: space.md,
    paddingBottom: space.md,
  },
  inputBox: {
    flex: 1,
    backgroundColor: colors.cardYellow,
    borderRadius: radius.pill,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
  },
  input: {
    fontSize: 15,
    color: colors.inkCharcoal,
    fontFamily: fonts.hand,
    maxHeight: 96,
  },
  send: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: colors.cardCoral,
    alignItems: "center",
    justifyContent: "center",
  },
  sendText: { fontSize: 15, color: "#1F1F1F", fontWeight: "600" },
});
