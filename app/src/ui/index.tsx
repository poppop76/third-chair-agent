import React, { useEffect, useRef } from "react";
import {
  Animated,
  Easing,
  Pressable,
  StyleProp,
  StyleSheet,
  Text,
  TextStyle,
  View,
  ViewStyle,
} from "react-native";

import { colors, motion, radius, shadow, space, Tone, toneColor } from "../theme";

/**
 * 纸片容器 —— 整个界面的基本单位。
 *
 * **RN 没有「每个角不同的圆角」**，所以原型的
 * `border-radius: 3px 10px 4px 8px`（手撕的不规则边）
 * 换成两件事：
 *   1. 一个略大的统一圆角（读起来还是「撕的」）；
 *   2. 一两度的歪斜 —— 手贴上去的纸本来就不平。
 * 歪斜比不规则圆角更能传出「手账」的感觉。
 */
export function Paper({
  tone = "cream",
  torn = false,
  rotate,
  elevation = "sm",
  style,
  children,
  ...rest
}: {
  tone?: Tone;
  /** 撕纸边（虚线毛边）。 */
  torn?: boolean;
  /** 手贴的歪斜（度）。 */
  rotate?: number;
  elevation?: keyof typeof shadow;
  style?: StyleProp<ViewStyle>;
  children?: React.ReactNode;
} & React.ComponentProps<typeof View>) {
  return (
    <View
      {...rest}
      style={[
        styles.paper,
        shadow[elevation],
        {
          backgroundColor: toneColor[tone],
          transform: rotate ? [{ rotate: `${rotate}deg` }] : undefined,
        },
        torn && styles.torn,
        style,
      ]}
    >
      {children}
    </View>
  );
}

/**
 * 纸胶带 —— 贴在纸角上的一条半透明胶带。
 *
 * 原型是绝对定位 + 虚线左右边；RN 一样。
 */
export function Tape({
  style,
  width = 72,
  rotate = -3,
}: {
  style?: StyleProp<ViewStyle>;
  width?: number;
  rotate?: number;
}) {
  return (
    <View
      pointerEvents="none"
      style={[
        styles.tape,
        shadow.sm,
        { width, transform: [{ rotate: `${rotate}deg` }] },
        style,
      ]}
    />
  );
}

/**
 * 纸片按钮 —— 按下去会缩一下再弹回来。
 *
 * 原型的按压动效是 `transform 140ms cubic-bezier(0.34,1.56,0.64,1)`，
 * RN 没有贝塞尔曲线，用 spring 逼近（见 theme.motion.press）。
 */
export function PaperButton({
  label,
  tone = "cream",
  primary = false,
  rotate,
  disabled,
  onPress,
  style,
  textStyle,
}: {
  label: string;
  tone?: Tone;
  /** 主按钮（珊瑚色、白字）。 */
  primary?: boolean;
  rotate?: number;
  disabled?: boolean;
  onPress?: () => void;
  style?: StyleProp<ViewStyle>;
  textStyle?: StyleProp<TextStyle>;
}) {
  const scale = useRef(new Animated.Value(1)).current;
  const to = (v: number) =>
    Animated.spring(scale, {
      toValue: v,
      useNativeDriver: true,
      ...motion.press,
    }).start();

  return (
    <Pressable
      disabled={disabled}
      onPressIn={() => to(0.9)}
      onPressOut={() => to(1)}
      onPress={onPress}
    >
      <Animated.View
        style={[
          styles.button,
          shadow.sm,
          {
            backgroundColor: primary ? toneColor.coral : toneColor[tone],
            transform: [
              { scale },
              ...(rotate ? [{ rotate: `${rotate}deg` }] : []),
            ],
            opacity: disabled ? 0.45 : 1,
          },
          style,
        ]}
      >
        <Text
          style={[
            styles.buttonText,
            { color: primary ? "#1F1F1F" : colors.inkCharcoal },
            textStyle,
          ]}
        >
          {label}
        </Text>
      </Animated.View>
    </Pressable>
  );
}

/**
 * 贴纸 —— 圆角的小色片，用来做「标签」「角标」。
 */
export function Sticker({
  children,
  tone = "yellow",
  rotate = -2,
  style,
}: {
  children?: React.ReactNode;
  tone?: Tone;
  rotate?: number;
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <View
      style={[
        styles.sticker,
        shadow.sm,
        {
          backgroundColor: toneColor[tone],
          transform: [{ rotate: `${rotate}deg` }],
        },
        style,
      ]}
    >
      {typeof children === "string" ? (
        <Text style={styles.stickerText}>{children}</Text>
      ) : (
        children
      )}
    </View>
  );
}

/**
 * 打字指示器 —— 三张翻来翻去的小纸条。
 *
 * 原型是 `paperFlip 1.6s ease-in-out infinite`，三张错开 0.35s。
 * RN 用 rotateY 插值 + native driver。
 */
export function TypingScrap({ text }: { text?: string }) {
  const spin = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(spin, {
          toValue: 1,
          duration: 800,
          easing: Easing.inOut(Easing.ease),
          useNativeDriver: true,
        }),
        Animated.timing(spin, {
          toValue: 0,
          duration: 800,
          easing: Easing.inOut(Easing.ease),
          useNativeDriver: true,
        }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [spin]);

  const rotateY = spin.interpolate({
    inputRange: [0, 1],
    outputRange: ["0deg", "180deg"],
  });

  return (
    <View style={styles.typingRow}>
      {[colors.cardPink, colors.cardBlue, colors.cardYellow].map((c, i) => (
        <Animated.View
          key={i}
          style={[
            styles.typingScrap,
            shadow.sm,
            {
              backgroundColor: c,
              transform: [{ rotateY }, { scaleX: spin.interpolate({
                inputRange: [0, 0.5, 1],
                outputRange: [1, 0.15, 1],
              }) }],
            },
          ]}
        />
      ))}
      {text ? <Text style={styles.typingText}>{text}</Text> : null}
    </View>
  );
}

/**
 * 底部导航 —— 对话 / 地图 / 记忆 / 我的。
 *
 * 原型用撕纸条做按钮，当前页是珊瑚色。
 */
export function TabBar({
  tabs,
  active,
  onChange,
}: {
  tabs: { key: string; label: string }[];
  active: string;
  onChange: (key: string) => void;
}) {
  return (
    <View style={styles.tabBar}>
      {tabs.map((t, i) => {
        const on = t.key === active;
        return (
          <Pressable
            key={t.key}
            style={styles.tabItem}
            onPress={() => onChange(t.key)}
          >
            <View
              style={[
                styles.tabPill,
                shadow.sm,
                {
                  backgroundColor: on ? toneColor.coral : toneColor.cream,
                  transform: [{ rotate: `${on ? -1 : i % 2 ? 1.4 : -1.2}deg` }],
                },
              ]}
            >
              <Text
                style={[
                  styles.tabText,
                  { color: on ? "#1F1F1F" : colors.inkCharcoal },
                ]}
              >
                {t.label}
              </Text>
            </View>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  paper: {
    borderRadius: radius.md,
    padding: space.md,
  },
  torn: {
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: colors.paperEdge,
    borderRadius: radius.lg,
  },
  tape: {
    position: "absolute",
    height: 20,
    backgroundColor: "rgba(245, 239, 224, 0.72)",
    borderLeftWidth: 1,
    borderRightWidth: 1,
    borderStyle: "dashed",
    borderColor: "rgba(58, 42, 24, 0.15)",
    borderRadius: 2,
  },
  button: {
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.md,
    alignSelf: "flex-start",
  },
  buttonText: {
    fontSize: 13,
    fontWeight: "500",
  },
  sticker: {
    paddingHorizontal: space.sm,
    paddingVertical: 3,
    borderRadius: radius.pill,
    alignSelf: "flex-start",
  },
  stickerText: {
    fontSize: 11,
    color: colors.inkCharcoal,
  },
  typingRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
  },
  typingScrap: {
    width: 12,
    height: 14,
    borderRadius: 3,
  },
  typingText: {
    marginLeft: 6,
    fontSize: 12,
    color: colors.pencilGray,
  },
  tabBar: {
    flexDirection: "row",
    gap: space.sm,
    paddingHorizontal: space.md,
    paddingTop: space.sm,
    paddingBottom: space.md,
    backgroundColor: colors.kraftPaper,
  },
  tabItem: {
    flex: 1,
  },
  tabPill: {
    paddingVertical: space.sm,
    borderRadius: radius.md,
    alignItems: "center",
  },
  tabText: {
    fontSize: 12,
    fontWeight: "500",
    color: colors.inkCharcoal,
  },
});
