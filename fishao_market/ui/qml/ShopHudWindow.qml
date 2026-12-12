import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: hudWindow
    objectName: "shopHudWindow"
    required property var market
    readonly property var hud: market ? market.shopHud : null
    readonly property int frameBorder: 6
    property int headerHeight: 28

    visible: hud ? (hud.enabled && hud.shopOpen && hud.useQmlWindow) : false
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
        anchors.fill: parent
        radius: 0
        border.color: "#592900"
        border.width: 1
        gradient: Gradient {
            GradientStop { position: 0.0; color: "#ba620a" }
            GradientStop { position: 1.0; color: "#8b4500" }
        }
        Accessible.role: Accessible.Pane
        Accessible.name: market ? market.words.hud_title : ""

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
                            text: (hud && hud.headers.fish) || (market ? market.words.hud_col_fish : "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.minColWidth
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers.min) || (market ? market.words.hud_col_min : "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.scoreColWidth
                            horizontalAlignment: Text.AlignHCenter
                            text: (hud && hud.headers.score) || (market ? market.words.hud_col_score : "")
                            color: "#5e3610"
                            font.pixelSize: headerBar.headerFontSize
                            font.bold: true
                            elide: Text.ElideRight
                        }
                        Label {
                            Layout.preferredWidth: innerPanel.maxColWidth
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers.max) || (market ? market.words.hud_col_max : "")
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
}
