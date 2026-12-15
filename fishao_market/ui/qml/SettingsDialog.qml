import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: settingsDialogRoot
    objectName: "settingsDialog"
    property var ctrl: null
    readonly property var words: ctrl && ctrl.words ? ctrl.words : ({})
    property string themeChoice: ""
    property string overlayChoice: ""

    function w(key, fallback) {
        var value = words ? words[key] : undefined
        return (value !== undefined && value !== null && String(value).length > 0) ? value : fallback
    }
    function currentThemeId() {
        if (themeChoice.length > 0) return themeChoice
        if (ctrl && ctrl.themeName) return ctrl.themeName
        return Theme.mode
    }
    function currentOverlayId() {
        if (overlayChoice.length > 0) return overlayChoice
        if (ctrl && ctrl.hudStyle) return ctrl.hudStyle
        if (ctrl && ctrl.overlayStyle) return ctrl.overlayStyle
        return "inline_pills"
    }
    function applyTheme(id) {
        themeChoice = id
        if (ctrl && typeof ctrl.setTheme === "function")
            ctrl.setTheme(id)
        else
            Theme.mode = id
    }
    function applyOverlay(id) {
        overlayChoice = id
        if (ctrl && typeof ctrl.setHudStyle === "function")
            ctrl.setHudStyle(id)
    }

    component ThemeCard: Rectangle {
        id: themeCard
        required property string optionId
        required property bool darkTag
        required property string fallbackName
        required property string fallbackDesc
        required property color sw1
        required property color sw2
        required property color sw3
        readonly property bool selected: optionId === settingsDialogRoot.currentThemeId()
        Layout.fillWidth: true
        implicitHeight: Math.max(76, cardContent.implicitHeight + 24)
        radius: 10
        color: themeCard.selected ? Theme.surface : Theme.paper
        border.width: (themeCard.selected || themeCard.activeFocus) ? 2 : 1
        border.color: themeCard.activeFocus ? Theme.teal
                      : themeCard.selected ? Theme.accent : Theme.line
        activeFocusOnTab: true
        Accessible.role: Accessible.RadioButton
        Accessible.checked: themeCard.selected
        Accessible.name: settingsDialogRoot.w("theme_" + optionId + "_name", fallbackName)
        Keys.onSpacePressed: (event) => { settingsDialogRoot.applyTheme(themeCard.optionId); event.accepted = true }
        Keys.onReturnPressed: (event) => { settingsDialogRoot.applyTheme(themeCard.optionId); event.accepted = true }
        Keys.onEnterPressed: (event) => { settingsDialogRoot.applyTheme(themeCard.optionId); event.accepted = true }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: settingsDialogRoot.applyTheme(themeCard.optionId)
        }
        RowLayout {
            id: cardContent
            anchors.fill: parent
            anchors.margins: 12
            spacing: 12
            RowLayout {
                Layout.preferredWidth: 72
                Layout.preferredHeight: 44
                spacing: 4
                Rectangle { Layout.fillWidth: true; Layout.fillHeight: true; radius: 6; color: themeCard.sw1; border.color: Theme.line }
                Rectangle { Layout.fillWidth: true; Layout.fillHeight: true; radius: 6; color: themeCard.sw2; border.color: Theme.line }
                Rectangle { Layout.fillWidth: true; Layout.fillHeight: true; radius: 6; color: themeCard.sw3; border.color: Theme.line }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                RowLayout {
                    spacing: 8
                    Label {
                        text: settingsDialogRoot.w("theme_" + themeCard.optionId + "_name", themeCard.fallbackName)
                        color: Theme.ink
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Rectangle {
                        implicitWidth: badgeLabel.implicitWidth + 14
                        implicitHeight: 20
                        radius: 10
                        color: themeCard.darkTag ? Theme.badgeBg : Theme.badgeAltBg
                        border.color: Theme.line
                        border.width: 1
                        Label {
                            id: badgeLabel
                            anchors.centerIn: parent
                            text: themeCard.darkTag
                                  ? settingsDialogRoot.w("settings_dark_tag", "Dark")
                                  : settingsDialogRoot.w("settings_light_tag", "Light")
                            color: themeCard.darkTag ? Theme.ink : Theme.muted
                            font.pixelSize: 10
                            font.bold: true
                        }
                    }
                }
                Label {
                    Layout.fillWidth: true
                    text: settingsDialogRoot.w("theme_" + themeCard.optionId + "_desc", themeCard.fallbackDesc)
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
            }
            Label {
                visible: themeCard.selected
                text: "✓"
                color: Theme.accent
                font.pixelSize: 17
                font.bold: true
                Layout.alignment: Qt.AlignTop
            }
        }
    }

    component OverlayCard: Rectangle {
        id: overlayCard
        required property string optionId
        required property string fallbackName
        required property string fallbackDesc
        readonly property bool selected: optionId === settingsDialogRoot.currentOverlayId()
        Layout.fillWidth: true
        implicitHeight: Math.max(76, cardContent.implicitHeight + 24)
        radius: 10
        color: overlayCard.selected ? Theme.surface : Theme.paper
        border.width: (overlayCard.selected || overlayCard.activeFocus) ? 2 : 1
        border.color: overlayCard.activeFocus ? Theme.teal
                      : overlayCard.selected ? Theme.accent : Theme.line
        activeFocusOnTab: true
        Accessible.role: Accessible.RadioButton
        Accessible.checked: overlayCard.selected
        Accessible.name: settingsDialogRoot.w("overlay_" + optionId + "_name", fallbackName)
        Keys.onSpacePressed: (event) => { settingsDialogRoot.applyOverlay(overlayCard.optionId); event.accepted = true }
        Keys.onReturnPressed: (event) => { settingsDialogRoot.applyOverlay(overlayCard.optionId); event.accepted = true }
        Keys.onEnterPressed: (event) => { settingsDialogRoot.applyOverlay(overlayCard.optionId); event.accepted = true }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: settingsDialogRoot.applyOverlay(overlayCard.optionId)
        }
        RowLayout {
            id: cardContent
            anchors.fill: parent
            anchors.margins: 12
            spacing: 12
            Rectangle {
                Layout.preferredWidth: 72
                Layout.preferredHeight: 44
                radius: 6
                color: Theme.surface
                border.color: Theme.line
                border.width: 1
                Row {
                    visible: overlayCard.optionId === "inline_pills"
                    anchors.centerIn: parent
                    spacing: 3
                    Rectangle { width: 16; height: 9; radius: 4; color: Theme.teal }
                    Rectangle { width: 16; height: 9; radius: 4; color: Theme.mint; border.color: Theme.accent }
                    Rectangle { width: 16; height: 9; radius: 4; color: Theme.gold }
                }
                Rectangle {
                    visible: overlayCard.optionId === "corner_gauge"
                    width: 24; height: 24; radius: 12
                    anchors.right: parent.right; anchors.rightMargin: 5
                    anchors.bottom: parent.bottom; anchors.bottomMargin: 5
                    color: Theme.mint; border.color: Theme.accent; border.width: 2
                }
                Row {
                    visible: overlayCard.optionId === "floating_tabs"
                    anchors.top: parent.top; anchors.topMargin: 5
                    anchors.horizontalCenter: parent.horizontalCenter
                    spacing: 3
                    Rectangle { width: 20; height: 9; radius: 3; color: Theme.teal }
                    Rectangle { width: 20; height: 9; radius: 3; color: Theme.paper; border.color: Theme.accent }
                }
                Rectangle {
                    visible: overlayCard.optionId === "side_panel"
                    width: 16; anchors.top: parent.top; anchors.bottom: parent.bottom
                    anchors.right: parent.right
                    color: Theme.mint; border.color: Theme.accent
                    Rectangle { anchors.fill: parent; anchors.margins: 3; color: Theme.paper; border.color: Theme.line }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label {
                    text: settingsDialogRoot.w("overlay_" + overlayCard.optionId + "_name", overlayCard.fallbackName)
                    color: Theme.ink
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                }
                Label {
                    Layout.fillWidth: true
                    text: settingsDialogRoot.w("overlay_" + overlayCard.optionId + "_desc", overlayCard.fallbackDesc)
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
            }
            Label {
                visible: overlayCard.selected
                text: "✓"
                color: Theme.accent
                font.pixelSize: 17
                font.bold: true
                Layout.alignment: Qt.AlignTop
            }
        }
    }

    title: w("settings_title", "Settings")
    modal: true
    width: Math.min(640, parent ? parent.width - 32 : 600)
    height: Math.min(640, parent && parent.height > 0 ? Math.max(320, parent.height - 32) : 600)
    anchors.centerIn: Overlay.overlay

    footer: Item {
        implicitHeight: settingsFooterRow.implicitHeight + 24
        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            height: 1
            color: Theme.line
        }
        RowLayout {
            id: settingsFooterRow
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 16
            anchors.topMargin: 12
            anchors.bottomMargin: 12
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "settingsCloseButton"
                text: (settingsDialogRoot.ctrl && settingsDialogRoot.ctrl.words && settingsDialogRoot.ctrl.words.settings_close) || "Close"
                onClicked: settingsDialogRoot.close()
            }
        }
    }

    background: Rectangle {
        color: Theme.paper
        border.color: Theme.line
        radius: 10
    }

    Flickable {
        id: flick
        anchors.fill: parent
        anchors.margins: 4
        clip: true
        contentHeight: contentCol.implicitHeight + 32
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        ColumnLayout {
            id: contentCol
            x: 16
            y: 16
            width: flick.width - 32
            spacing: 10

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_theme_section", "App theme")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_theme_note", "Choose a colour theme. The whole app changes instantly.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            ThemeCard {
                objectName: "themeOption_deep_ocean"
                optionId: "deep_ocean"; darkTag: true
                fallbackName: "Deep Ocean"
                fallbackDesc: "Midnight glassy blue-green. Calm, high contrast in the evening."
                sw1: "#0D1821"; sw2: "#14B8A6"; sw3: "#EAF4F6"
            }
            ThemeCard {
                objectName: "themeOption_dark_wood"
                optionId: "dark_wood"; darkTag: true
                fallbackName: "Dark Wood"
                fallbackDesc: "Warm dark wood and brass, like a cosy tackle tavern."
                sw1: "#1F150E"; sw2: "#E5A23C"; sw3: "#F6EAD7"
            }
            ThemeCard {
                objectName: "themeOption_alpine_lake"
                optionId: "alpine_lake"; darkTag: false
                fallbackName: "Alpine Lake"
                fallbackDesc: "Crisp light theme, clear as a mountain lake at noon."
                sw1: "#F4F7FA"; sw2: "#0B7A75"; sw3: "#13202B"
            }

            Item { Layout.fillWidth: true; Layout.preferredHeight: 10 }

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_overlay_section", "In-shop overlay style")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_overlay_note", "How prices are shown inside the in-game shop.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            OverlayCard {
                objectName: "overlayOption_inline_pills"
                optionId: "inline_pills"
                fallbackName: "Inline pills"
                fallbackDesc: "Small price pills right on each fish card in the shop."
            }
            OverlayCard {
                objectName: "overlayOption_corner_gauge"
                optionId: "corner_gauge"
                fallbackName: "Corner gauge"
                fallbackDesc: "A compact gauge in the corner with the best deals first."
            }
            OverlayCard {
                objectName: "overlayOption_floating_tabs"
                optionId: "floating_tabs"
                fallbackName: "Floating tabs"
                fallbackDesc: "Floating tabs above the shop cards, easy to scan."
            }
            OverlayCard {
                objectName: "overlayOption_side_panel"
                optionId: "side_panel"
                fallbackName: "Side panel"
                fallbackDesc: "A slim panel docked at the side of the shop window."
            }
        }
    }
}
