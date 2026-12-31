pragma Singleton
import QtQuick

// Selectable app themes. `mode` is driven from main.qml via a Binding to
// market.themeName; the default matches the Python-side default.
QtObject {
    property string mode: "alpine_lake"

    readonly property bool isDeepOcean: mode === "deep_ocean"
    readonly property bool isDarkWood: mode === "dark_wood"
    readonly property bool isDark: isDeepOcean || isDarkWood

    // alpine_lake (light) values are the final fallback in every ternary.
    readonly property color ocean: isDeepOcean ? "#0A141C" : isDarkWood ? "#19100A" : "#EAF4F3"
    readonly property color ink: isDeepOcean ? "#EAF4F6" : isDarkWood ? "#F6EAD7" : "#13202B"
    readonly property color muted: isDeepOcean ? "#8CAAB5" : isDarkWood ? "#BAA287" : "#526575"
    readonly property color teal: isDeepOcean ? "#14B8A6" : isDarkWood ? "#1E7A56" : "#0B7A75"
    readonly property color tealHover: isDeepOcean ? "#0F9A8A" : isDarkWood ? "#176345" : "#085E5A"
    readonly property color accent: isDeepOcean ? "#2DD4BF" : isDarkWood ? "#E5A23C" : "#0B7A75"
    readonly property color primaryText: isDeepOcean ? "#042420" : "#FFFFFF"
    readonly property color mint: isDeepOcean ? "#12393B" : isDarkWood ? "#432D15" : "#DCF3EB"
    readonly property color line: isDeepOcean ? "#21394B" : isDarkWood ? "#5A391B" : "#DCE4EC"
    readonly property color ground: isDeepOcean ? "#0D1821" : isDarkWood ? "#1F150E" : "#F4F7FA"
    readonly property color paper: isDeepOcean ? "#13222E" : isDarkWood ? "#2A1C13" : "#FFFFFF"
    readonly property color surface: isDeepOcean ? "#182B3A" : isDarkWood ? "#342318" : "#F7FAFC"
    readonly property color blue: isDeepOcean ? "#60A5FA" : isDarkWood ? "#7EB2EA" : "#365F91"
    readonly property color violet: isDeepOcean ? "#A78BFA" : isDarkWood ? "#C4A5F5" : "#6C4FA3"
    readonly property color up: isDeepOcean ? "#34D399" : isDarkWood ? "#4ADE80" : "#177A4D"
    readonly property color upBadgeBg: isDeepOcean ? "#123B2E" : isDarkWood ? "#193625" : "#DCF3EB"
    readonly property color down: isDeepOcean ? "#F87171" : isDarkWood ? "#F87171" : "#C44536"
    readonly property color downBadgeBg: isDeepOcean ? "#3D2226" : isDarkWood ? "#3A211B" : "#F9E8E5"
    readonly property color gold: isDeepOcean ? "#FBBF24" : isDarkWood ? "#E5A23C" : "#C08826"
    readonly property color danger: isDeepOcean ? "#F87171" : isDarkWood ? "#F87171" : "#B33A2B"

    readonly property color headerBg: isDeepOcean ? "#0A141C" : isDarkWood ? "#19100A" : "#EAF4F3"
    readonly property bool headerOnDark: isDark
    readonly property color headerInk: isDeepOcean ? "#F0F7F8" : isDarkWood ? "#F6EAD7" : "#13202B"
    readonly property color headerMuted: isDeepOcean ? "#93B2BC" : isDarkWood ? "#C2AA8C" : "#516575"
    readonly property color headerAccent: isDeepOcean ? "#2DD4BF" : isDarkWood ? "#E5A23C" : "#0B7A75"
    readonly property color headerButtonBg: isDeepOcean ? "#162B3A" : isDarkWood ? "#2A1C13" : "#FFFFFF"
    readonly property color headerButtonHover: isDeepOcean ? "#1E3A4F" : isDarkWood ? "#38261A" : "#DCF3EB"
    readonly property color headerButtonBorder: isDeepOcean ? "#2A4A5E" : isDarkWood ? "#5A391B" : "#BFD9D3"
    readonly property color headerBadgeBg: isDeepOcean ? "#122A3A" : isDarkWood ? "#432D15" : "#FFFFFF"
    readonly property color headerBadgeActiveBg: isDeepOcean ? "#0F766E" : isDarkWood ? "#1E7A56" : "#DCF3EB"
    readonly property color headerBadgeBorder: isDeepOcean ? "#2A4A5E" : isDarkWood ? "#5A391B" : "#BFD9D3"
    readonly property color headerBadgeText: isDeepOcean ? "#F0F7F8" : isDarkWood ? "#F6EAD7" : "#13202B"

    readonly property color footerBg: isDeepOcean ? "#0B151D" : isDarkWood ? "#1A110B" : "#EAEFF4"
    readonly property color buttonHover: isDeepOcean ? "#1B3142" : isDarkWood ? "#38261A" : "#E6F2EE"
    readonly property color buttonDisabledBg: isDeepOcean ? "#1B2C3A" : isDarkWood ? "#2E2015" : "#EAF0EE"
    readonly property color buttonDisabledText: isDeepOcean ? "#5F7C8A" : isDarkWood ? "#8A755C" : "#788D8B"
    readonly property color buttonDarkDisabledBg: isDeepOcean ? "#162B3A" : isDarkWood ? "#2E2015" : "#D8E4E1"
    readonly property color focusRingDark: isDeepOcean ? "#2DD4BF" : isDarkWood ? "#E5A23C" : "#0B7A75"

    readonly property color rowHover: isDeepOcean ? "#1B3142" : isDarkWood ? "#38261A" : "#EEF4F7"
    readonly property color rowDivider: isDeepOcean ? "#1B3040" : isDarkWood ? "#422B1A" : "#E7EEF3"
    readonly property color tableHeaderBg: isDeepOcean ? "#162938" : isDarkWood ? "#312015" : "#EEF3F7"
    readonly property color inputBg: isDeepOcean ? "#0F1C27" : isDarkWood ? "#22160E" : "#F7FAFC"
    readonly property color inputBorder: isDeepOcean ? "#21394B" : isDarkWood ? "#5A391B" : "#DCE4EC"
    readonly property color switchTrack: isDeepOcean ? "#0F1D28" : isDarkWood ? "#21150D" : "#E9EEF3"
    readonly property color badgeBg: isDeepOcean ? "#12393B" : isDarkWood ? "#432D15" : "#DCF3EB"
    readonly property color badgeAltBg: isDeepOcean ? "#182B3A" : isDarkWood ? "#342318" : "#EAF0F8"
    readonly property color overlayBackdrop: isDeepOcean ? "#B30D1821" : isDarkWood ? "#B31F150E" : "#D9FFFFFF"
    readonly property color starEmpty: isDeepOcean ? "#324B5C" : isDarkWood ? "#59412C" : "#C9D6E0"

    readonly property color chartAxis: isDeepOcean ? "#3D5A6E" : isDarkWood ? "#6E5138" : "#A8BCC9"
    readonly property color chartGrid: isDeepOcean ? "#1D3345" : isDarkWood ? "#3A2818" : "#DFE9EF"
    readonly property color chartGridMinor: isDeepOcean ? "#162938" : isDarkWood ? "#2E2015" : "#EDF3F6"
    readonly property color chartBand: isDeepOcean ? "#2A2340" : isDarkWood ? "#3A2C1C" : "#EFE9F6"
    readonly property color chartBandCustom: isDeepOcean ? "#1F60A5FA" : isDarkWood ? "#1F7EB2EA" : "#12365F91"
    readonly property color chartMin: isDeepOcean ? "#C89B6A" : isDarkWood ? "#C89B6A" : "#80603D"
    readonly property color chartMax: isDeepOcean ? "#F28B71" : isDarkWood ? "#F28B71" : "#A04B35"
    readonly property color chartPopupBg: isDeepOcean ? "#182B3A" : isDarkWood ? "#342318" : "#FFFFFF"
    readonly property color chartPopupBorder: isDeepOcean ? "#2A4A5E" : isDarkWood ? "#5A391B" : "#A4B5C1"
    readonly property color chartDashed: isDeepOcean ? "#6E93A5" : isDarkWood ? "#A98A68" : "#778E9A"
    readonly property color chartException: isDeepOcean ? "#F472B6" : isDarkWood ? "#F472B6" : "#A21CAF"
}
