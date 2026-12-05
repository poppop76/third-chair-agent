import React, { useState } from "react";
import { SafeAreaView, StatusBar, StyleSheet, View } from "react-native";

import { colors } from "./src/theme";
import { TabBar } from "./src/ui";
import ChatScreen from "./src/screens/ChatScreen";
import IntroScreen from "./src/screens/IntroScreen";
import LoginScreen from "./src/screens/LoginScreen";
import MapScreen from "./src/screens/MapScreen";
import MemoryScreen from "./src/screens/MemoryScreen";
import MeScreen from "./src/screens/MeScreen";
import PairScreen from "./src/screens/PairScreen";

/** 底部四个 tab（原型：对话 / 地图 / 记忆 / 我的）。 */
const TABS = [
  { key: "chat", label: "对话" },
  { key: "map", label: "地图" },
  { key: "memory", label: "记忆" },
  { key: "me", label: "我的" },
];

type TabKey = "chat" | "map" | "memory" | "me";

/**
 * 导航 —— 极简状态机。
 *
 * 为什么不用 react-navigation：
 *   这个 App 的页面层级很浅（介绍 -> 登录 -> 配对 -> 四个 tab），
 *   而 react-navigation 是**原生依赖**（要 screens / safe-area-context），
 *   每加一个原生依赖就多一份编译风险。
 *   浅层导航自己写更省事，也让 APK 小一截。
 */
export default function App() {
  const [stage, setStage] = useState<"intro" | "login" | "pair">("intro");
  const [tab, setTab] = useState<TabKey>("chat");
  const [paired, setPaired] = useState(false);

  const body = (() => {
    if (stage === "intro") {
      return (
        <IntroScreen
          onEnter={() => setStage("login")}
          onSkip={() => setStage("pair")}
        />
      );
    }
    if (stage === "login") {
      return <LoginScreen onDone={() => setStage("pair")} />;
    }
    if (stage === "pair") {
      return (
        <PairScreen
          onDone={() => {
            setPaired(true);
            setTab("chat");
          }}
        />
      );
    }
    switch (tab) {
      case "map":
        return <MapScreen />;
      case "memory":
        return <MemoryScreen />;
      case "me":
        return <MeScreen />;
      default:
        return <ChatScreen paired={paired} />;
    }
  })();

  const showTabs = stage === "pair" && paired;

  return (
    <SafeAreaView style={styles.root}>
      <StatusBar barStyle="dark-content" backgroundColor={colors.kraftPaper} />
      <View style={styles.body}>{body}</View>
      {showTabs ? (
        <TabBar tabs={TABS} active={tab} onChange={(k) => setTab(k as TabKey)} />
      ) : null}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    backgroundColor: colors.kraftPaper,
  },
  body: {
    flex: 1,
  },
});
