import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Window {
    id: hudWindow
    objectName: "shopHudWindow"
    required property var market
    readonly property var hud: market ? market.shopHud : null

    visible: hud ? (hud.enabled && hud.shopOpen && hud.useQmlWindow) : false
    x: hud ? hud.hudX : 0
    y: hud ? hud.hudY : 0
    width: hud ? hud.hudWidth : 400
    height: hud ? hud.hudHeight : 200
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

        // Inner cream / skin-tone parchment panel
        Rectangle {
            anchors.fill: parent
            anchors.margins: 6
            radius: 0
            color: "#f8f1e0"
            border.color: "#703408"
            border.width: 1
            clip: true

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 1
                spacing: 0

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: 32
                    color: "#efe0b6"
                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 10
                        anchors.rightMargin: 10
                        spacing: 6

                        Label {
                            Layout.fillWidth: true
                            text: (hud && hud.headers.fish) || (market ? market.words.hud_col_fish : "")
                            color: "#5e3610"
                            font.pixelSize: 11
                            font.bold: true
                        }
                        Label {
                            Layout.preferredWidth: 54
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers.min) || (market ? market.words.hud_col_min : "")
                            color: "#5e3610"
                            font.pixelSize: 11
                            font.bold: true
                        }
                        Label {
                            Layout.preferredWidth: 84
                            horizontalAlignment: Text.AlignHCenter
                            text: (hud && hud.headers.change) || (market ? market.words.hud_col_change : "")
                            color: "#5e3610"
                            font.pixelSize: 11
                            font.bold: true
                        }
                        Label {
                            Layout.preferredWidth: 54
                            horizontalAlignment: Text.AlignRight
                            text: (hud && hud.headers.max) || (market ? market.words.hud_col_max : "")
                            color: "#5e3610"
                            font.pixelSize: 11
                            font.bold: true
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

                // Visible fish rows: image -> name -> min -> % vs typical -> max
                ListView {
                    id: hudList
                    objectName: "shopHudList"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.topMargin: 4
                    Layout.bottomMargin: 4
                    interactive: false
                    clip: true
                    model: hud ? hud.rows : []

                    delegate: Rectangle {
                        required property var modelData
                        required property int index
                        width: hudList.width
                        height: 52
                        color: index % 2 === 1 ? "#f2e8cc" : "transparent"

                        Rectangle {
                            visible: index > 0
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            anchors.top: parent.top
                            height: 1
                            color: "#e0cc94"
                        }

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            spacing: 6

                            // 1. Fish thumbnail cropped from live shop row
                            Item {
                                Layout.preferredWidth: 54
                                Layout.fillHeight: true
                                Image {
                                    anchors.centerIn: parent
                                    width: 52
                                    height: 36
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
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }

                            // 3. Minimum price
                            Label {
                                Layout.preferredWidth: 54
                                horizontalAlignment: Text.AlignRight
                                text: modelData.minText
                                color: modelData.rangeIsEstimate ? "#7a5b3a" : "#3a200a"
                                font.pixelSize: 12
                            }

                            // 4. % vs typical badge (sharp rectangle, color + arrow + sign)
                            Rectangle {
                                Layout.preferredWidth: 84
                                Layout.preferredHeight: 24
                                radius: 0
                                color: modelData.changeTone === "up" ? "#daf2e0"
                                     : modelData.changeTone === "down" ? "#faded8"
                                     : "#eadec0"
                                border.width: 1
                                border.color: modelData.changeTone === "up" ? "#94cca6"
                                            : modelData.changeTone === "down" ? "#e2a096"
                                            : "#ccba8e"
                                Label {
                                    anchors.centerIn: parent
                                    text: modelData.changeText
                                    color: modelData.changeTone === "up" ? "#186e3e"
                                         : modelData.changeTone === "down" ? "#ae2e24"
                                         : "#664c2e"
                                    font.pixelSize: 12
                                    font.bold: true
                                }
                            }

                            // 5. Maximum price
                            Label {
                                Layout.preferredWidth: 54
                                horizontalAlignment: Text.AlignRight
                                text: modelData.maxText
                                color: modelData.rangeIsEstimate ? "#7a5b3a" : "#3a200a"
                                font.pixelSize: 12
                            }
                        }
                    }
                }
            }
        }
    }
}
