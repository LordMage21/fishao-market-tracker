import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: hudWindow
    objectName: "shopHudWindow"
    // Qt boundary: polymorphic QObject - the real Market or a focused test double.
    required property var market
    // Qt boundary: QVariantMap of localized strings (Market.words).
    readonly property var w: market ? market.words : ({})
    // Qt boundary: polymorphic QObject - ShopHudService or a focused test double.
    readonly property var hud: market ? market.shopHud : null
    readonly property int frameBorder: 6
    property int headerHeight: 28
    readonly property string hudStyle: (hud && hud.hudStyle) ? hud.hudStyle : "side_panel"
    readonly property bool isOverlayStyle: hudStyle === "inline_pills" || hudStyle === "corner_gauge" || hudStyle === "floating_tabs"

    visible: hud ? (hud.enabled && hud.shopOpen && hud.useQmlWindow && !hud.overlaySuppressed) : false
    opacity: hud ? Math.max(0.3, Math.min(1.0, hud.hudOpacity / 100.0)) : 1.0
    x: hud ? hud.hudX : 0
    y: hud ? hud.hudY : 0
    width: hud ? hud.hudWidth : 400
    height: hud ? hud.hudHeight : 360
    color: "transparent"
    flags: Qt.FramelessWindowHint
         | Qt.WindowStaysOnTopHint
         | Qt.Tool
         | Qt.WindowTransparentForInput
         | Qt.WindowDoesNotAcceptFocus

    onVisibleChanged: {
        if (visible && hud) {
            // Pass the window object itself: Qt Quick does not expose winId to QML,
            // so the Python side resolves the native handle via window.winId().
            hud.attachNativeWindow(hudWindow)
        }
    }

    // Sharp wooden outer frame matching John's FISHAO shop dialog.
    Rectangle {
        id: outerFrame
        objectName: "shopHudCard"
        visible: !hudWindow.isOverlayStyle
        anchors.fill: parent
        radius: 0
        border.color: "#592900"
        border.width: 1
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#ba620a" }
            GradientStop { position: 1.0; color: "#8b4500" }
        }
        Accessible.role: Accessible.Pane
        Accessible.name: hudWindow.w.hud_title || ""

        // Top/left warm bevel highlight
        Rectangle {
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 1; height: 1; color: "#eeba6b"
        }
        Rectangle {
            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
            anchors.margins: 1; width: 1; color: "#eeba6b"
        }

        // Inner dark trim right outside the cream surface
        Rectangle {
            anchors.fill: parent
            anchors.margins: hudWindow.frameBorder - 1
            radius: 0
            color: "transparent"
            border.color: "#703408"
            border.width: 1
        }

        // Inner cream / skin-tone parchment panel
        Rectangle {
            id: innerPanel
            anchors.fill: parent
            anchors.margins: hudWindow.frameBorder
            radius: 0
            color: "#f8f1e0"
            clip: true

            readonly property int innerW: width
            readonly property bool narrow: innerW < 240
            readonly property int colPad: narrow ? Math.max(3, Math.round(innerW * 0.02)) : Math.max(6, Math.round(innerW * 0.025))
            readonly property int colGap: narrow ? Math.max(2, Math.round(innerW * 0.012)) : Math.max(4, Math.round(innerW * 0.015))
            readonly property int minColWidth: narrow ? Math.max(28, Math.round(40 * (innerW / 240.0))) : Math.max(40, Math.round(innerW * 0.135))
            readonly property int scoreColWidth: narrow ? Math.max(42, Math.round(58 * (innerW / 240.0))) : Math.max(58, Math.round(innerW * 0.21))
            readonly property int maxColWidth: minColWidth
            readonly property int thumbColWidth: narrow
                ? Math.max(22, Math.min(Math.round(hudList.exactRowHeight * 1.15), Math.round(34 * (innerW / 240.0))))
                : Math.max(34, Math.min(Math.round(hudList.exactRowHeight * 1.15), Math.round(innerW * 0.135)))

            ColumnLayout {
                anchors.fill: parent
                spacing: 0

                Rectangle {
                    id: headerBar
                    Layout.fillWidth: true
                    Layout.preferredHeight: hudWindow.headerHeight
                    implicitHeight: hudWindow.headerHeight
                    color: "#efe0b6"
                    readonly property int headerFontSize: innerPanel.innerW < 220 ? 9 : (innerPanel.innerW < 300 ? 10 : 11)
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: innerPanel.colPad
                        anchors.rightMargin: innerPanel.colPad
                        spacing: innerPanel.colGap

                        Label {
                            Layout.fillWidth: true
                            text: (hud && hud.headers && hud.headers.fish) || (hudWindow.w.hud_col_fish || "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.minColWidth
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers && hud.headers.min) || (hudWindow.w.hud_col_min || "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.scoreColWidth
                            horizontalAlignment: Text.AlignHCenter
                            text: (hud && hud.headers && hud.headers.score) || (hudWindow.w.hud_col_score || "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.maxColWidth
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers && hud.headers.max) || (hudWindow.w.hud_col_max || "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        height: 1
                        color: "#e0cc94"
                    }
                }

                // Visible fish rows: image -> name -> min -> sale value -> max
                ListView {
                    id: hudList
                    objectName: "shopHudList"
                    readonly property real exactRowHeight: count > 0 ? height / count : height
                    readonly property int primaryFontSize: innerPanel.innerW < 220 ? 11 : ((exactRowHeight < 38 || innerPanel.innerW < 300) ? 12 : ((exactRowHeight >= 60 && innerPanel.innerW >= 420) ? 14 : 13))
                    readonly property int secondaryFontSize: innerPanel.innerW < 220 ? 10 : ((exactRowHeight < 38 || innerPanel.innerW < 300) ? 11 : ((exactRowHeight >= 60 && innerPanel.innerW >= 420) ? 13 : 12))
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.topMargin: 0
                    Layout.bottomMargin: 0
                    interactive: false
                    boundsBehavior: Flickable.StopAtBounds
                    clip: true
                    model: hud ? hud.rows : []

                    delegate: Rectangle {
                        id: rowDelegate
                        // Qt boundary: delegate modelData - QVariantMap of one HUD row from ShopHudService.rows.
                        required property var modelData
                        required property int index
                        width: hudList.width
                        height: hudList.count > 0
                            ? (Math.round((index + 1) * hudList.height / hudList.count) - Math.round(index * hudList.height / hudList.count))
                            : hudList.height
                        color: index % 2 === 1 ? "#f2e8cc" : "transparent"

                        Rectangle {
                            visible: index > 0
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.leftMargin: innerPanel.colPad
                            anchors.rightMargin: innerPanel.colPad
                            anchors.top: parent.top
                            height: 1
                            color: "#e0cc94"
                        }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: innerPanel.colPad
                            anchors.rightMargin: innerPanel.colPad
                            spacing: innerPanel.colGap

                            // 1. Fish thumbnail cropped from live shop row
                            Item {
                                Layout.preferredWidth: innerPanel.thumbColWidth
                                Layout.fillHeight: true
                                Image {
                                    anchors.centerIn: parent
                                    width: Math.max(16, innerPanel.thumbColWidth - 2)
                                    height: Math.max(16, parent.height - Math.max(6, Math.round(parent.height * 0.16)))
                                    fillMode: Image.PreserveAspectFit
                                    smooth: true
                                    cache: false
                                    source: modelData.thumbnail || ""
                                }
                            }

                            // 2. Fish name
                            Label {
                                Layout.fillWidth: true
                                text: modelData.displayName
                                color: "#3a200a"
                                font.pixelSize: hudList.primaryFontSize
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }

                            // 3. Minimum price
                            Label {
                                Layout.preferredWidth: innerPanel.minColWidth
                                horizontalAlignment: Text.AlignRight
                                text: modelData.minText
                                color: modelData.rangeIsEstimate ? "#7a5b3a" : "#3a200a"
                                font.pixelSize: hudList.secondaryFontSize
                                elide: Text.ElideRight
                            }

                            // 4. Sale value relative to the target price (green from 90 %)
                            Rectangle {
                                Layout.preferredWidth: innerPanel.scoreColWidth
                                Layout.preferredHeight: Math.max(16, Math.min(Math.round(hudList.primaryFontSize * 1.9), rowDelegate.height - Math.max(6, Math.round(rowDelegate.height * 0.18))))
                                radius: 0
                                color: modelData.scoreTone === "up" ? "#daf2e0" : "#eadec0"
                                border.width: 1
                                border.color: modelData.scoreTone === "up" ? "#94cca6" : "#ccba8e"
                                Label {
                                    anchors.centerIn: parent
                                    width: parent.width - 4
                                    horizontalAlignment: Text.AlignHCenter
                                    elide: Text.ElideRight
                                    text: modelData.scoreText
                                    color: modelData.scoreTone === "up" ? "#186e3e" : "#664c2e"
                                    font.pixelSize: hudList.primaryFontSize
                                    font.bold: true
                                }
                            }

                            // 5. Maximum price
                            Label {
                                Layout.preferredWidth: innerPanel.maxColWidth
                                horizontalAlignment: Text.AlignRight
                                text: modelData.maxText
                                color: modelData.rangeIsEstimate ? "#7a5b3a" : "#3a200a"
                                font.pixelSize: hudList.secondaryFontSize
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }
        }
    }

    // Transparent in-shop overlay styles: the window stays 100% transparent
    // everywhere outside the per-row pills, gauges and tabs.
    Item {
        id: overlayLayer
        objectName: "shopHudOverlay"
        anchors.fill: parent
        visible: hudWindow.isOverlayStyle

        function formatScore(value, tier) {
            if (value === null || value === undefined || isNaN(value)) return ""
            if (value >= 100) return "100%"
            return Math.min(99, Math.round(value)) + "%"
        }
        function formatPill(value, tier, shiny, scoreText) {
            var core
            if (value !== null && value !== undefined && !isNaN(value) && value >= 0) {
                core = overlayLayer.formatScore(value, tier)
            } else {
                core = String(scoreText || "").replace("▲", "").replace("▼", "").replace("★", "")
                core = core.replace(/^\s+|\s+$/g, "").replace(/\s+/g, " ")
            }
            var arrow = tier === "high" ? "▲ " : (tier === "low" ? "▼ " : "")
            return (shiny ? "★ " : "") + arrow + core
        }
        function pillDigitsText(value, scoreText) {
            if (value !== null && value !== undefined && !isNaN(value) && value >= 0) {
                return overlayLayer.formatScore(value, "")
            }
            var core = String(scoreText || "").replace("▲", "").replace("▼", "").replace("★", "")
            return core.replace(/^\s+|\s+$/g, "").replace(/\s+/g, " ")
        }
        function pillEffPx(basePx, availW, digitW, starW, triW, gapCount) {
            var gap = Math.max(2, Math.round(basePx * 0.26))
            var total = digitW + starW + triW + gap * gapCount
            if (total <= availW || total <= 0) return basePx
            return Math.max(6, Math.floor(basePx * availW / total))
        }

        ListView {
            id: overlayList
            objectName: "shopHudOverlayList"
            anchors.fill: parent
            interactive: false
            boundsBehavior: Flickable.StopAtBounds
            clip: false
            model: hud ? hud.rows : []

            delegate: Item {
                id: overlayRow
                // Qt boundary: delegate modelData - QVariantMap of one HUD row from ShopHudService.rows.
                required property var modelData
                required property int index
                width: overlayList.width
                height: overlayList.count > 0
                    ? (Math.round((index + 1) * overlayList.height / overlayList.count) - Math.round(index * overlayList.height / overlayList.count))
                    : overlayList.height

                readonly property bool isPlaceholder: modelData.isPlaceholder === true || modelData.fishId === 0
                // Qt boundary: scoreValue arrives as a QVariant double or null.
                // A -1 sentinel keeps the "no score" case expressible in a real
                // property; every consumer below still guards with >= 0.
                readonly property real rawScore: (modelData.scoreValue === null || modelData.scoreValue === undefined) ? -1 : modelData.scoreValue
                readonly property bool hasNumericScore: !isNaN(rawScore) && rawScore >= 0
                readonly property bool hasScore: hasNumericScore
                    || (modelData.scoreText && modelData.scoreText !== "—" && modelData.scoreText !== "")
                readonly property string tier: modelData.overlayTier ? modelData.overlayTier
                    : (hasNumericScore ? (rawScore >= 90 ? "high" : (rawScore >= 65 ? "mid" : "low")) : (modelData.scoreTone === "up" ? "high" : "mid"))
                readonly property string inlineBg: tier === "high" ? "#dff6ea" : (tier === "low" ? "#fde2df" : "#fef1d1")
                readonly property string inlineBorder: tier === "high" ? "#9cd5b7" : (tier === "low" ? "#e3b0aa" : "#e4cb8e")
                readonly property string inlineFg: tier === "high" ? "#115e43" : (tier === "low" ? "#8c2b29" : "#6f4908")
                readonly property string tabBg: tier === "high" ? "#d6f5e8" : (tier === "low" ? "#fbe2e2" : "#fdf0d0")
                readonly property string tabBorderColor: tier === "high" ? "#24a276" : (tier === "low" ? "#cd5656" : "#c88922")
                readonly property string tabFg: tier === "high" ? "#096644" : (tier === "low" ? "#a02828" : "#8d560c")
                readonly property string badgeColor: tier === "high" ? "#4ba35f" : (tier === "low" ? "#df6557" : "#e89f28")
                readonly property string barColor: tier === "high" ? "#5ba362" : (tier === "low" ? "#d57363" : "#e5b34c")
                readonly property string rangeText: modelData.compactRangeText || ""
                readonly property bool isShiny: modelData.shiny === true
                readonly property string shinyPrefix: isShiny ? "★ " : ""
                readonly property string pillLabel: overlayLayer.formatPill(rawScore, tier, isShiny, modelData.scoreText)
                readonly property string pillDigits: overlayLayer.pillDigitsText(rawScore, modelData.scoreText)
                readonly property string badgeLabel: shinyPrefix + (hasNumericScore ? overlayLayer.formatScore(rawScore, tier)
                    : (modelData.scoreText ? modelData.scoreText : ""))
                readonly property string scoreLabel: pillLabel
                readonly property int livePrice: (modelData.livePrice === null || modelData.livePrice === undefined) ? -1 : modelData.livePrice
                readonly property real rangeX0Frac: livePrice < 0 ? 0.453 : (livePrice < 10 ? 0.445 : (livePrice < 100 ? 0.453 : (livePrice < 1000 ? 0.466 : 0.480)))
                readonly property int floatingTabHeight: Math.max(8, height - Math.max(2, Math.round(height * 0.052)) - Math.max(2, Math.round(height * 0.072)))
                readonly property int floatingRadius: Math.max(2, Math.min(11, Math.round(floatingTabHeight * 0.14), Math.max(2, Math.floor(width / 3))))
                readonly property int tabPillX: Math.max(5, Math.round(width * 0.062))
                readonly property int tabPillW: Math.min(Math.max(36, Math.round(width * 0.515)), Math.max(8, width - tabPillX - 2))
                readonly property int tabRangeX: tabPillX + tabPillW + Math.max(4, Math.round(width * 0.048))

                // inline_pills: single-line pill on top, plain range text below (no box).
                Item {
                    visible: hudWindow.hudStyle === "inline_pills" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    Rectangle {
                        id: inlinePillRect
                        x: Math.round(parent.width * 0.507)
                        y: Math.round(parent.height * 0.16)
                        width: Math.max(8, Math.round(parent.width * 0.586) - x)
                        height: Math.max(8, Math.round(parent.height * 0.53) - y)
                        radius: Math.max(2, Math.min(8, Math.round(height * 0.34)))
                        color: overlayRow.inlineBg
                        border.width: 1
                        border.color: overlayRow.inlineBorder
                        Accessible.role: Accessible.StaticText
                        Accessible.name: overlayRow.pillLabel
                        readonly property int basePx: Math.max(6, Math.round(height * 0.52))
                        readonly property int effPx: overlayLayer.pillEffPx(basePx, Math.max(8, width - 6), inlineDigitMetrics.width, overlayRow.isShiny ? basePx : 0, overlayRow.tier !== "mid" ? Math.max(5, Math.round(basePx * 0.56)) : 0, (overlayRow.isShiny ? 1 : 0) + (overlayRow.tier !== "mid" ? 1 : 0))
                        TextMetrics {
                            id: inlineDigitMetrics
                            text: overlayRow.pillDigits
                            font.bold: true
                            font.pixelSize: inlinePillRect.basePx
                        }
                        Row {
                            anchors.centerIn: parent
                            spacing: Math.max(2, Math.round(inlinePillRect.effPx * 0.26))
                            Label {
                                visible: overlayRow.isShiny
                                anchors.verticalCenter: parent.verticalCenter
                                text: "★"
                                color: overlayRow.inlineFg
                                font.pixelSize: inlinePillRect.effPx
                                font.bold: true
                            }
                            Canvas {
                                visible: overlayRow.tier !== "mid"
                                anchors.verticalCenter: parent.verticalCenter
                                width: Math.max(5, Math.round(inlinePillRect.effPx * 0.56))
                                height: Math.max(4, Math.round(inlinePillRect.effPx * 0.48))
                                property string tier: overlayRow.tier
                                property string triColor: overlayRow.inlineFg
                                onPaint: {
                                    var ctx = getContext("2d")
                                    ctx.clearRect(0, 0, width, height)
                                    ctx.fillStyle = triColor
                                    ctx.beginPath()
                                    if (tier === "high") {
                                        ctx.moveTo(width / 2, 0)
                                        ctx.lineTo(width, height)
                                        ctx.lineTo(0, height)
                                    } else {
                                        ctx.moveTo(0, 0)
                                        ctx.lineTo(width, 0)
                                        ctx.lineTo(width / 2, height)
                                    }
                                    ctx.closePath()
                                    ctx.fill()
                                }
                                onTierChanged: requestPaint()
                                onTriColorChanged: requestPaint()
                                onWidthChanged: requestPaint()
                                onHeightChanged: requestPaint()
                            }
                            Label {
                                anchors.verticalCenter: parent.verticalCenter
                                text: overlayRow.pillDigits
                                color: overlayRow.inlineFg
                                font.pixelSize: inlinePillRect.effPx
                                font.bold: true
                                elide: Text.ElideNone
                            }
                        }
                    }
                    Label {
                        visible: overlayRow.rangeText !== ""
                        x: Math.round(parent.width * 0.507) - Math.round(parent.width * 0.004)
                        y: Math.round(parent.height * 0.58)
                        width: Math.max(8, Math.round(parent.width * 0.586) - Math.round(parent.width * 0.507) + Math.round(parent.width * 0.004) * 2)
                        height: Math.max(6, Math.round(parent.height * 0.85) - y)
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        text: overlayRow.rangeText
                        color: "#73614c"
                        font.pixelSize: Math.max(6, Math.round(parent.height * 0.20))
                        font.weight: Font.Medium
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 6
                        elide: Text.ElideNone
                        Accessible.role: Accessible.StaticText
                        Accessible.name: overlayRow.rangeText
                    }
                }

                // corner_gauge: solid corner badge, parenthesized range by price, slim bottom bar.
                Item {
                    visible: hudWindow.hudStyle === "corner_gauge" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    Rectangle {
                        x: Math.round(parent.width * 0.008)
                        y: Math.max(2, Math.round(parent.height * 0.065))
                        width: Math.max(26, Math.round(parent.width * (overlayRow.isShiny ? 0.072 : 0.056)))
                        height: Math.max(13, Math.round(parent.height * 0.275))
                        radius: Math.max(2, Math.min(4, Math.round(height * 0.26)))
                        color: overlayRow.badgeColor
                        border.width: 0
                        Accessible.role: Accessible.StaticText
                        Accessible.name: overlayRow.badgeLabel
                        Label {
                            anchors.fill: parent
                            anchors.leftMargin: 2
                            anchors.rightMargin: 2
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            text: overlayRow.badgeLabel
                            color: "white"
                            font.pixelSize: Math.max(6, Math.round(height * 0.60))
                            font.bold: true
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 6
                            elide: Text.ElideNone
                            Accessible.role: Accessible.StaticText
                            Accessible.name: overlayRow.badgeLabel
                        }
                    }
                    Label {
                        visible: overlayRow.rangeText !== ""
                        x: Math.round(parent.width * overlayRow.rangeX0Frac)
                        y: Math.round(parent.height * 0.50)
                        width: Math.max(12, Math.round(parent.width * 0.584) - x)
                        height: Math.max(6, Math.round(parent.height * 0.78) - y)
                        horizontalAlignment: Text.AlignLeft
                        verticalAlignment: Text.AlignVCenter
                        text: "(" + overlayRow.rangeText + ")"
                        color: "#73634b"
                        font.pixelSize: Math.max(6, Math.round(parent.height * 0.205))
                        font.weight: Font.Medium
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 6
                        elide: Text.ElideNone
                        Accessible.role: Accessible.StaticText
                        Accessible.name: "(" + overlayRow.rangeText + ")"
                    }
                    Rectangle {
                        x: Math.round(parent.width * 0.250)
                        y: Math.round(parent.height * 0.858)
                        width: Math.max(1, Math.round(parent.width * 0.980) - x)
                        height: Math.max(2, Math.round(parent.height * 0.055))
                        radius: height / 2
                        color: "#e2d7c3"
                        Rectangle {
                            width: parent.width * (overlayRow.hasNumericScore ? Math.max(0.06, Math.min(1.0, overlayRow.rawScore / 100)) : 0.06)
                            height: parent.height
                            radius: height / 2
                            color: overlayRow.barColor
                        }
                    }
                }

                // floating_tabs: flush-left wood-bordered cream tab, pill + range beside it.
                Item {
                    visible: hudWindow.hudStyle === "floating_tabs" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    clip: true
                    Rectangle {
                        x: -overlayRow.floatingRadius
                        y: Math.max(2, Math.round(parent.height * 0.052))
                        width: parent.width + overlayRow.floatingRadius
                        height: overlayRow.floatingTabHeight
                        radius: overlayRow.floatingRadius
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: "#f5efdf" }
                            GradientStop { position: 1.0; color: "#ebe0c7" }
                        }
                        border.width: Math.max(1.5, Math.min(3.0, height * 0.032))
                        border.color: "#a45817"
                        Accessible.role: Accessible.StaticText
                        Accessible.name: overlayRow.pillLabel
                        Rectangle {
                            id: floatingPillRect
                            x: overlayRow.tabPillX + overlayRow.floatingRadius
                            y: Math.max(0, Math.round((parent.height - height) / 2))
                            width: overlayRow.tabPillW
                            height: Math.min(parent.height, Math.max(14, Math.round(parent.height * 0.43)))
                            radius: Math.max(3, Math.min(11, Math.round(height * 0.34)))
                            color: overlayRow.tabBg
                            border.width: Math.max(1.2, Math.min(2.2, overlayRow.floatingTabHeight * 0.025))
                            border.color: overlayRow.tabBorderColor
                            Accessible.role: Accessible.StaticText
                            Accessible.name: overlayRow.pillLabel
                            readonly property int basePx: Math.max(6, Math.round(height * 0.52))
                            readonly property int effPx: overlayLayer.pillEffPx(basePx, Math.max(8, width - 6), floatingDigitMetrics.width, overlayRow.isShiny ? basePx : 0, overlayRow.tier !== "mid" ? Math.max(5, Math.round(basePx * 0.56)) : 0, (overlayRow.isShiny ? 1 : 0) + (overlayRow.tier !== "mid" ? 1 : 0))
                            TextMetrics {
                                id: floatingDigitMetrics
                                text: overlayRow.pillDigits
                                font.bold: true
                                font.pixelSize: floatingPillRect.basePx
                            }
                            Row {
                                anchors.centerIn: parent
                                spacing: Math.max(2, Math.round(floatingPillRect.effPx * 0.26))
                                Label {
                                    visible: overlayRow.isShiny
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: "★"
                                    color: overlayRow.tabFg
                                    font.pixelSize: floatingPillRect.effPx
                                    font.bold: true
                                }
                                Canvas {
                                    visible: overlayRow.tier !== "mid"
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: Math.max(5, Math.round(floatingPillRect.effPx * 0.56))
                                    height: Math.max(4, Math.round(floatingPillRect.effPx * 0.48))
                                    property string tier: overlayRow.tier
                                    property string triColor: overlayRow.tabFg
                                    onPaint: {
                                        var ctx = getContext("2d")
                                        ctx.clearRect(0, 0, width, height)
                                        ctx.fillStyle = triColor
                                        ctx.beginPath()
                                        if (tier === "high") {
                                            ctx.moveTo(width / 2, 0)
                                            ctx.lineTo(width, height)
                                            ctx.lineTo(0, height)
                                        } else {
                                            ctx.moveTo(0, 0)
                                            ctx.lineTo(width, 0)
                                            ctx.lineTo(width / 2, height)
                                        }
                                        ctx.closePath()
                                        ctx.fill()
                                    }
                                    onTierChanged: requestPaint()
                                    onTriColorChanged: requestPaint()
                                    onWidthChanged: requestPaint()
                                    onHeightChanged: requestPaint()
                                }
                                Label {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: overlayRow.pillDigits
                                    color: overlayRow.tabFg
                                    font.pixelSize: floatingPillRect.effPx
                                    font.bold: true
                                    elide: Text.ElideNone
                                }
                            }
                        }
                        Label {
                            visible: overlayRow.rangeText !== ""
                            x: overlayRow.tabRangeX + overlayRow.floatingRadius
                            width: Math.max(12, overlayRow.width - overlayRow.tabRangeX - Math.max(4, Math.round(overlayRow.width * 0.04)))
                            anchors.verticalCenter: parent.verticalCenter
                            height: parent.height
                            horizontalAlignment: Text.AlignLeft
                            verticalAlignment: Text.AlignVCenter
                            text: overlayRow.rangeText
                            color: "#613e1f"
                            font.pixelSize: Math.max(6, Math.round(parent.height * 0.235))
                            font.weight: Font.DemiBold
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 6
                            elide: Text.ElideNone
                            Accessible.role: Accessible.StaticText
                            Accessible.name: overlayRow.rangeText
                        }
                    }
                }
            }
        }
    }
}
