import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: hudWindow
    objectName: "shopHudWindow"
    required property var market
    readonly property var w: market ? market.words : ({})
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
                required property var modelData
                required property int index
                width: overlayList.width
                height: overlayList.count > 0
                    ? (Math.round((index + 1) * overlayList.height / overlayList.count) - Math.round(index * overlayList.height / overlayList.count))
                    : overlayList.height

                readonly property bool isPlaceholder: modelData.isPlaceholder === true || modelData.fishId === 0
                readonly property var rawScore: modelData.scoreValue
                readonly property bool hasScore: rawScore !== null && rawScore !== undefined && !isNaN(rawScore) && rawScore >= 0
                    || (!hasNumericScore && modelData.scoreText && modelData.scoreText !== "—" && modelData.scoreText !== "")
                readonly property bool hasNumericScore: rawScore !== null && rawScore !== undefined && !isNaN(rawScore) && rawScore >= 0
                readonly property string tier: modelData.overlayTier ? modelData.overlayTier
                    : (hasNumericScore ? (rawScore >= 90 ? "high" : (rawScore >= 65 ? "mid" : "low")) : (modelData.scoreTone === "up" ? "high" : "mid"))
                readonly property string bgColor: tier === "high" ? "#dcfce7" : (tier === "low" ? "#fee2e2" : "#fef3c7")
                readonly property string borderColor: tier === "high" ? "#16a34a" : (tier === "low" ? "#dc2626" : "#d97706")
                readonly property string fgColor: tier === "high" ? "#065f46" : (tier === "low" ? "#991b1b" : "#92400e")
                readonly property string barColor: tier === "high" ? "#10b981" : (tier === "low" ? "#ef4444" : "#f59e0b")
                readonly property string rangeText: modelData.compactRangeText || ""
                readonly property string shinyPrefix: modelData.shiny === true ? "★ " : ""
                readonly property string scoreLabel: shinyPrefix + (hasNumericScore ? overlayLayer.formatScore(rawScore, tier)
                    : (modelData.scoreText ? modelData.scoreText : ""))
                readonly property string badgeLabel: shinyPrefix + (hasNumericScore ? overlayLayer.formatScore(rawScore, tier)
                    : (modelData.scoreText ? modelData.scoreText : ""))
                readonly property int topFontSize: Math.max(10, Math.min(15, Math.round(8.5 + height * 0.095)))
                readonly property int badgeFontSize: Math.max(9, Math.min(13, Math.round(7.5 + height * 0.085)))
                readonly property int rangeFontSize: Math.max(10, Math.min(14, Math.round(height * 0.24)))
                readonly property int smallFontSize: Math.max(8, Math.min(10, Math.round(height * 0.22)))

                // inline_pills: rounded badge strictly inside the clear lower pocket.
                Item {
                    visible: hudWindow.hudStyle === "inline_pills" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    Rectangle {
                        x: Math.round(parent.width * 0.472)
                        y: Math.round(parent.height * 0.43)
                        width: Math.max(8, Math.round(parent.width * 0.596) - x)
                        height: Math.max(8, parent.height - Math.round(parent.height * 0.43) - Math.max(2, Math.round(parent.height * 0.06)))
                        radius: Math.max(1, Math.min(9, Math.round(height / 2)))
                        color: overlayRow.bgColor
                        border.width: 1
                        border.color: overlayRow.borderColor
                        Accessible.role: Accessible.StaticText
                        Accessible.name: overlayRow.scoreLabel
                        Column {
                            anchors.fill: parent
                            spacing: 0
                            Label {
                                width: parent.width
                                height: overlayRow.rangeText !== "" && parent.parent.height >= 26 ? parent.height * 0.58 : parent.height
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                text: overlayRow.scoreLabel
                                color: overlayRow.fgColor
                                font.pixelSize: overlayRow.topFontSize
                                font.bold: true
                                elide: Text.ElideRight
                            }
                            Label {
                                visible: overlayRow.rangeText !== "" && parent.parent.height >= 26
                                width: parent.width
                                height: parent.parent.height - parent.children[0].height
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                text: overlayRow.rangeText
                                color: "#7a5b3a"
                                font.pixelSize: overlayRow.smallFontSize
                                elide: Text.ElideRight
                            }
                        }
                    }
                }

                // corner_gauge: solid corner badge, range pocket and bottom gauge bar.
                Item {
                    visible: hudWindow.hudStyle === "corner_gauge" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    Rectangle {
                        x: Math.round(parent.width * 0.012)
                        y: Math.max(2, Math.round(parent.height * 0.06))
                        width: Math.max(32, Math.round(parent.width * 0.088))
                        height: Math.max(14, Math.round(parent.height * 0.34))
                        radius: Math.max(1, Math.min(4, Math.round(height / 2)))
                        color: overlayRow.fgColor
                        Label {
                            anchors.fill: parent
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            text: overlayRow.badgeLabel
                            color: "white"
                            font.pixelSize: overlayRow.badgeFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        visible: overlayRow.rangeText !== ""
                        x: Math.round(parent.width * 0.468)
                        y: Math.round(parent.height * 0.48)
                        width: Math.max(12, Math.round(parent.width * 0.596) - x)
                        height: Math.max(8, parent.height - Math.round(parent.height * 0.48) - Math.max(4, Math.round(parent.height * 0.14)))
                        radius: Math.max(1, Math.min(4, Math.round(height / 2)))
                        color: "#d2fdf5e0"
                        border.width: 1
                        border.color: "#5a7a5b3a"
                        Label {
                            anchors.fill: parent
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            text: overlayRow.rangeText
                            color: "#7a5b3a"
                            font.pixelSize: overlayRow.rangeFontSize
                            elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        x: Math.round(parent.width * 0.235)
                        width: Math.max(1, Math.round(parent.width * 0.96) - x)
                        height: Math.max(2, 3)
                        y: parent.height - Math.max(2, 2) - height
                        radius: height / 2
                        color: "#5a785a32"
                        Rectangle {
                            width: parent.width * (overlayRow.hasNumericScore ? Math.max(0.06, Math.min(1.0, overlayRow.rawScore / 100)) : 0.06)
                            height: parent.height
                            radius: height / 2
                            color: overlayRow.barColor
                        }
                    }
                }

                // floating_tabs: bookmark tab docked flush on the left edge.
                Item {
                    visible: hudWindow.hudStyle === "floating_tabs" && !overlayRow.isPlaceholder && overlayRow.hasScore
                    anchors.fill: parent
                    Rectangle {
                        x: 0
                        y: Math.max(2, Math.round(parent.height * 0.09))
                        width: parent.width
                        height: Math.max(8, parent.height - Math.max(2, Math.round(parent.height * 0.09)) * 2)
                        radius: Math.max(1, Math.min(10, Math.round(height / 2)))
                        color: "#f9f0d8"
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: "#fdf7e8" }
                            GradientStop { position: 1.0; color: "#f4e8ce" }
                        }
                        border.width: 1.5
                        border.color: "#a55410"
                        Rectangle {
                            x: 0; y: 0; width: parent.radius; height: parent.height
                            color: "#f9f0d8"
                            Rectangle {
                                anchors.fill: parent
                                gradient: Gradient {
                                    GradientStop { position: 0.0; color: "#fdf7e8" }
                                    GradientStop { position: 1.0; color: "#f4e8ce" }
                                }
                            }
                        }
                        Rectangle {
                            x: Math.max(2, Math.round(parent.parent.width * 0.03))
                            y: Math.max(2, Math.round(parent.height * 0.16))
                            width: Math.max(16, Math.round(parent.parent.width * 0.52) - x)
                            height: Math.max(8, parent.height - Math.max(2, Math.round(parent.height * 0.16)) * 2)
                            radius: Math.max(1, Math.min(7, Math.round(height / 2)))
                            color: overlayRow.bgColor
                            border.width: 1
                            border.color: overlayRow.borderColor
                            Label {
                                anchors.fill: parent
                                horizontalAlignment: Text.AlignHCenter
                                verticalAlignment: Text.AlignVCenter
                                text: overlayRow.scoreLabel
                                color: overlayRow.fgColor
                                font.pixelSize: overlayRow.topFontSize
                                font.bold: true
                                elide: Text.ElideRight
                            }
                        }
                        Label {
                            visible: overlayRow.rangeText !== ""
                            x: Math.round(parent.parent.width * 0.56)
                            width: Math.max(8, parent.parent.width - x - Math.max(2, Math.round(parent.parent.width * 0.03)))
                            anchors.verticalCenter: parent.verticalCenter
                            horizontalAlignment: Text.AlignRight
                            text: overlayRow.rangeText
                            color: "#7a5b3a"
                            font.pixelSize: overlayRow.rangeFontSize
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
    }
}
