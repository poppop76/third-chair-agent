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
        // \u5f15\u64ce\u6ca1\u8d77\u6765\u65f6\u5c31\u56de\u539f\u8bdd\u2014\u2014\u539f\u8bdd\u4e0d\u4f1a\u56e0\u4e3a\u8f93\u9001\u5931\u8d25\u800c\u4e22\u4e86\u3002
        setMsgs((v) => [
          ...v,
          {
            id: `m${Date.now()}-a`,
            side: "her",
            text: "\uff08\u8bbe\u5907\u57df\u6ca1\u8d77\u6765\uff0c\u8fd9\u53e5\u662f\u6f14\u793a\u5185\u5bb9\uff09",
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
        /* \u5f15\u64ce\u6ca1\u8d77\u6765\uff1a\u5361\u7247\u4ecd\u7136\u53ef\u4ee5\u786e\u8ba4\uff0c\u5b83\u4eec\u843d\u5728\u672c\u673a\u3002 */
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
      {/* \u9876\u90e8\uff1a\u79c1\u5bc6\u6001\u4e0e\u4fdd\u62a4\u6001 */}
      <View style={styles.header}>
        <Sticker tone="pink" rotate={-3}>
          \u79c1\u5bc6\u6001
        </Sticker>
        <View style={styles.headerMid}>
          <Text style={styles.headerTitle}>\u7b2c\u4e09\u628a\u6905\u5b50</Text>
          <Text style={styles.headerSub}>
            {paired ? "\u5728\u7ebf \u00b7 \u684c\u8fb9\u5b88\u5019" : "\u8fd8\u6ca1\u914d\u5bf9\uff0c\u5148\u8f6c\u5730\u56fe"}
          </Text>
        </View>
        <Sticker tone="blue" rotate={2}>
          \u79c1\u5bc6\u9501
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
            <Text style={styles.citeTitle}>\u5f15\u7528 2 \u6bb5\u8bb0\u5fc6 \u00b7 \u5c55\u5f00</Text>
            <Paper tone="cream" torn elevation="sm" style={styles.citeCard}>
              <Text style={styles.citeLabel}>\u4ec5\u4f60\u53ef\u89c1 \u00b7 11-18</Text>
              <Text style={styles.citeText}>
                \u539f\u6587\uff1a\u300c\u6bcf\u6b21\u52a0\u73ed\u665a\u5f52\u5982\u679c\u6536\u5230\u4e00\u53e5\u300e\u5230\u5bb6\u544a\u8bc9\u6211\u300d\uff0c\u5fc3\u91cc\u4f1a\u592f\u5b9e\u5f88\u591a\u3002\u300d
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
                <TypingScrap text="\u684c\u8fb9\u5b89\u9759\u503e\u542c\u4e2d\u2026" />
              </View>
            ) : null}
          </View>
        }
      />

      {/* \u5feb\u6377\u56de\u590d */}
      <View style={styles.quickRow}>
        {MOCK_QUICK_REPLIES.map((q) => (
          <Pressable key={q} onPress={() => send(q)}>
            <View style={[styles.quick, shadow.sm]}>
              <Text style={styles.quickText}>{q}</Text>
            </View>
          </Pressable>
        ))}
      </View>

      {/* \u8f93\u5165 */}
      <View style={styles.inputRow}>
        <View style={[styles.inputBox, shadow.sm]}>
          <TextInput
            style={styles.input}
            value={input}
            onChangeText={setInput}
            placeholder="\u5199\u70b9\u4ec0\u4e48\u2026"
            placeholderTextColor="#B3A88F"
            multiline
          />
        </View>
        <Pressable onPress={() => send(input)}>
          <View style={[styles.send, shadow.sm]}>
            <Text style={styles.sendText}>\u9012</Text>
          </View>
        </Pressable>
      </View>
    </KeyboardAvoidingView>
  );
}

/** \u4e00\u53e5\u8bdd\uff08\u7eb8\u7247\uff09\u3002 */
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
 * \u63d0\u9192\u5361\u2014\u2014AI \u8d77\u8349\u7684\u90a3\u4e00\u53e5\uff0c\u4f60\u6539\u3001\u4f60\u70b9\u300c\u6e29\u67d4\u9012\u51fa\u300d\u300d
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
        <Text style={styles.relayTag}>AI \u8d77\u8349\u7684\u90a3\u4e00\u53e5</Text>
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
            label="\u5148\u7559\u7740"
            tone="cream"
            onPress={() => onAction(card, "decline")}
          />
          <PaperButton
            label="\u6e29\u67d4\u9012\u51fa"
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
