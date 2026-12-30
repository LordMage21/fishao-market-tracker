import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import FishaoMarket 1.0

Dialog {
    id: settingsDialogRoot
    objectName: "settingsDialog"
    required property Market ctrl
    // Qt boundary: QVariantMap of localized strings (Market.words).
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
    function collectCards(item, out) {
        if (!item || !item.children) return
        for (var i = 0; i < item.children.length; i++) {
            var child = item.children[i]
            if (child && child.activeFocusOnTab) out.push(child)
            collectCards(child, out)
        }
    }
    function moveCardFocus(current, delta) {
        var cards = []
        collectCards(contentCol, cards)
        var idx = cards.indexOf(current)
        if (idx < 0) return
        var nextIdx = Math.max(0, Math.min(cards.length - 1, idx + delta))
        cards[nextIdx].forceActiveFocus()
    }
    function applyOverlay(id) {
        overlayChoice = id
        if (ctrl && typeof ctrl.setHudStyle === "function")
            ctrl.setHudStyle(id)
    }
    function currentRecognitionId() {
        if (ctrl && ctrl.hudRecognition) return ctrl.hudRecognition
        return "names"
    }
    function applyRecognition(id) {
        if (id === "icons" && !(ctrl && ctrl.assetPackHasDescriptors))
            return
        if (ctrl && typeof ctrl.setHudRecognition === "function")
            ctrl.setHudRecognition(id)
    }
    function assetPackStatus() {
        if (!ctrl) return ""
        if (!ctrl.assetPackRoot) return w("settings_assets_none", "No usable asset pack found.")
        var desc = ctrl.assetPackHasDescriptors
            ? w("settings_assets_yes", "yes")
            : w("settings_assets_no", "no")
        return w("settings_assets_found", "Found: {count} thumbnails, HUD descriptors: {desc}")
            .replace("{count}", String(ctrl.assetPackFishCount))
            .replace("{desc}", desc)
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
        Keys.onDownPressed: (event) => { settingsDialogRoot.moveCardFocus(themeCard, 1); event.accepted = true }
        Keys.onUpPressed: (event) => { settingsDialogRoot.moveCardFocus(themeCard, -1); event.accepted = true }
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
        Keys.onDownPressed: (event) => { settingsDialogRoot.moveCardFocus(overlayCard, 1); event.accepted = true }
        Keys.onUpPressed: (event) => { settingsDialogRoot.moveCardFocus(overlayCard, -1); event.accepted = true }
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
                Item {
                    visible: overlayCard.optionId === "inline_pills"
                    anchors.fill: parent
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        y: 9; width: 36; height: 13; radius: 4
                        color: "#dff6ea"; border.color: "#a2d8bc"; border.width: 1
                    }
                    Rectangle {
                        anchors.horizontalCenter: parent.horizontalCenter
                        y: 27; width: 22; height: 3; radius: 1.5
                        color: "#73614c"
                    }
                }
                Item {
                    visible: overlayCard.optionId === "corner_gauge"
                    anchors.fill: parent
                    Rectangle {
                        x: 5; y: 5; width: 22; height: 12; radius: 3
                        color: "#4ba35f"
                        Rectangle {
                            anchors.centerIn: parent
                            width: 12; height: 3; radius: 1.5
                            color: "white"
                        }
                    }
                    Label {
                        x: 32; y: 15
                        text: "(22–54)"
                        color: "#73634b"; font.pixelSize: 7
                    }
                    Rectangle {
                        anchors.left: parent.left; anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        anchors.leftMargin: 6; anchors.rightMargin: 6; anchors.bottomMargin: 5
                        height: 3; radius: 1.5
                        color: "#e2d7c3"
                        Rectangle {
                            anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
                            width: parent.width * 0.72; radius: 1.5
                            color: "#5ba362"
                        }
                    }
                }
                Rectangle {
                    visible: overlayCard.optionId === "floating_tabs"
                    anchors.left: parent.left; anchors.right: parent.right
                    anchors.leftMargin: 0; anchors.rightMargin: 5
                    anchors.verticalCenter: parent.verticalCenter
                    height: 18; radius: 5
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: "#f5efdf" }
                        GradientStop { position: 1.0; color: "#ebe0c7" }
                    }
                    border.color: "#a45817"; border.width: 1.5
                    Rectangle {
                        x: 0; y: 0; width: parent.radius; height: parent.height
                        gradient: Gradient {
                            GradientStop { position: 0.0; color: "#f5efdf" }
                            GradientStop { position: 1.0; color: "#ebe0c7" }
                        }
                    }
                    Rectangle {
                        x: 4; anchors.verticalCenter: parent.verticalCenter
                        width: 30; height: 11; radius: 4
                        color: "#d6f5e8"; border.color: "#24a276"; border.width: 1
                    }
                    Rectangle {
                        x: 37; anchors.verticalCenter: parent.verticalCenter
                        width: 16; height: 3; radius: 1.5
                        color: "#613e1f"
                    }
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

    component RecognitionCard: Rectangle {
        id: recognitionCard
        required property string optionId
        required property string fallbackName
        required property string fallbackDesc
        property bool optionEnabled: true
        property string disabledDesc: ""
        readonly property bool selected: optionId === settingsDialogRoot.currentRecognitionId()
        Layout.fillWidth: true
        implicitHeight: Math.max(64, recCardContent.implicitHeight + 20)
        radius: 10
        opacity: recognitionCard.optionEnabled ? 1.0 : 0.55
        color: recognitionCard.selected ? Theme.surface : Theme.paper
        border.width: (recognitionCard.selected || recognitionCard.activeFocus) ? 2 : 1
        border.color: recognitionCard.activeFocus ? Theme.teal
                      : recognitionCard.selected ? Theme.accent : Theme.line
        activeFocusOnTab: recognitionCard.optionEnabled
        Accessible.role: Accessible.RadioButton
        Accessible.checked: recognitionCard.selected
        Accessible.name: settingsDialogRoot.w("recognition_" + optionId + "_name", fallbackName)
        Keys.onDownPressed: (event) => { settingsDialogRoot.moveCardFocus(recognitionCard, 1); event.accepted = true }
        Keys.onUpPressed: (event) => { settingsDialogRoot.moveCardFocus(recognitionCard, -1); event.accepted = true }
        Keys.onSpacePressed: (event) => {
            if (recognitionCard.optionEnabled) settingsDialogRoot.applyRecognition(recognitionCard.optionId)
            event.accepted = true
        }
        Keys.onReturnPressed: (event) => {
            if (recognitionCard.optionEnabled) settingsDialogRoot.applyRecognition(recognitionCard.optionId)
            event.accepted = true
        }
        Keys.onEnterPressed: (event) => {
            if (recognitionCard.optionEnabled) settingsDialogRoot.applyRecognition(recognitionCard.optionId)
            event.accepted = true
        }
        MouseArea {
            anchors.fill: parent
            enabled: recognitionCard.optionEnabled
            cursorShape: recognitionCard.optionEnabled ? Qt.PointingHandCursor : Qt.ForbiddenCursor
            onClicked: settingsDialogRoot.applyRecognition(recognitionCard.optionId)
        }
        RowLayout {
            id: recCardContent
            anchors.fill: parent
            anchors.margins: 10
            spacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Label {
                    text: settingsDialogRoot.w("recognition_" + recognitionCard.optionId + "_name", recognitionCard.fallbackName)
                    color: Theme.ink
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
                Label {
                    Layout.fillWidth: true
                    text: recognitionCard.optionEnabled
                          ? settingsDialogRoot.w("recognition_" + recognitionCard.optionId + "_desc", recognitionCard.fallbackDesc)
                          : (recognitionCard.disabledDesc.length > 0
                             ? recognitionCard.disabledDesc
                             : settingsDialogRoot.w("recognition_" + recognitionCard.optionId + "_desc", recognitionCard.fallbackDesc))
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
            }
            Label {
                visible: recognitionCard.selected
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
                text: settingsDialogRoot.w("settings_theme_note", "Choose a light or dark app theme. Changes apply immediately.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            ThemeCard {
                objectName: "themeOption_deep_ocean"
                optionId: "deep_ocean"; darkTag: true
                fallbackName: "Deep Ocean Glass"
                fallbackDesc: "Midnight ocean slate with glass cards and bioluminescent teal accents."
                sw1: "#0D1821"; sw2: "#14B8A6"; sw3: "#EAF4F6"
            }
            ThemeCard {
                objectName: "themeOption_dark_wood"
                optionId: "dark_wood"; darkTag: true
                fallbackName: "Warm Dark Wood / Tavern"
                fallbackDesc: "Dark walnut panels, brass trim, and warm cream text matching the shop."
                sw1: "#1F150E"; sw2: "#E5A23C"; sw3: "#F6EAD7"
            }
            ThemeCard {
                objectName: "themeOption_alpine_lake"
                optionId: "alpine_lake"; darkTag: false
                fallbackName: "Crisp Alpine Lake"
                fallbackDesc: "Clean modern daylight light theme with a soft frost-teal header."
                sw1: "#F4F7FA"; sw2: "#0B7A75"; sw3: "#13202B"
            }

            Item { Layout.fillWidth: true; Layout.preferredHeight: 10 }

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_overlay_section", "In-game shop overlay (FISHAO)")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_overlay_note", "Choose how sale value and price ranges are shown while the shop is open.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            OverlayCard {
                objectName: "overlayOption_inline_pills"
                optionId: "inline_pills"
                fallbackName: "Clean inline pills inside rows"
                fallbackDesc: "Compact % value pill and min–max range inside each row's open pocket."
            }
            OverlayCard {
                objectName: "overlayOption_corner_gauge"
                optionId: "corner_gauge"
                fallbackName: "Corner badge on fish icon + bottom price gauge"
                fallbackDesc: "Corner % badge on the fish icon, range near price, and slim bottom gauge bar."
            }
            OverlayCard {
                objectName: "overlayOption_floating_tabs"
                optionId: "floating_tabs"
                fallbackName: "Frameless floating row tabs"
                fallbackDesc: "Individual slim bookmark tabs docked to the right of each row with no outer box."
            }
            OverlayCard {
                objectName: "overlayOption_side_panel"
                optionId: "side_panel"
                fallbackName: "Classic side panel"
                fallbackDesc: "Full wooden side panel with all columns attached flush on the right."
            }
            Label {
                objectName: "overlayLegend"
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_overlay_legend", "~ = estimated price · ★ = shiny fish · green from 90%")
                Accessible.name: text
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            Item { Layout.fillWidth: true; Layout.preferredHeight: 10 }

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_section", "HUD behavior and opacity")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_recognition_label", "HUD fish recognition")
                color: Theme.ink
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_recognition_desc", "Choose a single fish recognition method for the in-game shop. Icon recognition requires a valid external asset pack with descriptors.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            RecognitionCard {
                objectName: "recognitionOption_names"
                optionId: "names"
                optionEnabled: true
                fallbackName: "By fish name"
                fallbackDesc: "Reads Czech and English fish names directly from shop rows (works without external images)."
            }
            RecognitionCard {
                objectName: "recognitionOption_icons"
                optionId: "icons"
                optionEnabled: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.assetPackHasDescriptors : false
                fallbackName: "By fish icons (descriptors)"
                fallbackDesc: "Matches fish icons against an external fish_icon_descriptors.bin file."
                disabledDesc: settingsDialogRoot.w("recognition_icons_unavailable", "Requires an external asset pack with fish_icon_descriptors.bin (configure below).")
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Label {
                    text: settingsDialogRoot.w("settings_hud_opacity", "HUD opacity")
                    color: Theme.ink
                    font.pixelSize: 13
                }
                Slider {
                    id: hudOpacitySlider
                    objectName: "hudOpacitySlider"
                    Layout.fillWidth: true
                    from: 30
                    to: 100
                    stepSize: 5
                    value: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.hudOpacity : 100
                    Accessible.name: settingsDialogRoot.w("settings_hud_opacity", "HUD opacity")
                    onMoved: { if (settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.previewHudOpacity(Math.round(value)) }
                    onPressedChanged: { if (!pressed && settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setHudOpacity(Math.round(value)) }
                    onActiveFocusChanged: { if (!activeFocus && settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setHudOpacity(Math.round(value)) }
                }
                Label {
                    objectName: "hudOpacityValue"
                    text: Math.round(hudOpacitySlider.value) + " %"
                    color: Theme.ink
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                    Layout.preferredWidth: 44
                }
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_opacity_desc", "30% is more transparent, 100% is fully opaque. Changes apply immediately.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            CheckBox {
                id: hudAutoArmBox
                objectName: "hudAutoArmBox"
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_auto_arm", "Arm the HUD automatically at startup")
                Accessible.name: settingsDialogRoot.w("settings_hud_auto_arm", "Arm the HUD automatically at startup")
                checked: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.hudAutoArm : false
                onToggled: { if (settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setHudAutoArm(checked) }
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_hud_auto_arm_desc", "After startup the HUD is only armed (its shortcut is registered). Capture never starts by itself; start it with the keyboard shortcut.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.captureResetAvailable : false
                spacing: 4
                ActionButton {
                    id: resetCaptureButton
                    objectName: "resetCaptureButton"
                    Layout.alignment: Qt.AlignLeft
                    text: settingsDialogRoot.w("settings_reset_capture", "Reset screen selection")
                    hint: settingsDialogRoot.w("settings_reset_capture", "Reset screen selection")
                    onClicked: {
                        if (settingsDialogRoot.ctrl && settingsDialogRoot.ctrl.resetCaptureSelection())
                            resetCaptureDone.visible = true
                    }
                }
                Label {
                    Layout.fillWidth: true
                    text: settingsDialogRoot.w("settings_reset_capture_desc", "Stops active capture and clears the saved window or screen selection for the HUD.")
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
                Label {
                    id: resetCaptureDone
                    objectName: "resetCaptureDone"
                    visible: false
                    text: settingsDialogRoot.w("settings_reset_capture_done", "Screen selection was reset.")
                    color: Theme.teal
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }

            Item { Layout.fillWidth: true; Layout.preferredHeight: 10 }

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_sync_section", "Price synchronization")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            CheckBox {
                id: serverSyncAuto
                objectName: "serverSyncAuto"
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_server_sync_auto", "Automatically sync prices from the server at startup")
                Accessible.name: settingsDialogRoot.w("settings_server_sync_auto", "Automatically sync prices from the server at startup")
                checked: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.serverSyncAuto : true
                onToggled: { if (settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setServerSyncAuto(checked) }
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_server_sync_auto_desc", "Fetches new prices in the background from the central HTTPS server at startup. When turned off, the app never contacts the server automatically; manual updates remain available.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            CheckBox {
                id: pricingAutoSync
                objectName: "pricingAutoSync"
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_pricing_auto_sync", "Automatically sync pricing defaults from the server at startup")
                Accessible.name: settingsDialogRoot.w("settings_pricing_auto_sync", "Automatically sync pricing defaults from the server at startup")
                checked: settingsDialogRoot.ctrl ? settingsDialogRoot.ctrl.pricingAutoSync : true
                onToggled: { if (settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setPricingAutoSync(checked) }
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_pricing_auto_sync_desc", "Fetches default formula values, multipliers and system exceptions from the central HTTPS server at startup. Your own saved price calculation and user exceptions always take precedence.")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            Item { Layout.fillWidth: true; Layout.preferredHeight: 10 }

            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_assets_section", "External fish assets")
                color: Theme.ink
                font.pixelSize: 16
                font.weight: Font.DemiBold
            }
            Label {
                Layout.fillWidth: true
                text: settingsDialogRoot.w("settings_assets_desc", "This repository does not bundle FISHAO artwork. Choose a folder with your own compatible asset pack (fish/*.webp and fish_icon_descriptors.bin).")
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Label {
                objectName: "assetPackPathLabel"
                Layout.fillWidth: true
                text: settingsDialogRoot.ctrl && String(settingsDialogRoot.ctrl.assetPackDir).length > 0
                      ? settingsDialogRoot.w("settings_assets_selected", "Selected path:") + " "
                            + settingsDialogRoot.ctrl.assetPackDir
                      : settingsDialogRoot.ctrl && settingsDialogRoot.ctrl.assetPackRoot
                        ? settingsDialogRoot.w("settings_assets_auto_found", "Auto-detected:") + " "
                              + settingsDialogRoot.ctrl.assetPackRoot
                        : settingsDialogRoot.w("settings_assets_auto", "Auto-detect (none found)")
                color: Theme.ink
                font.pixelSize: 12
                elide: Text.ElideMiddle
            }
            Label {
                objectName: "assetPackStatusLabel"
                Layout.fillWidth: true
                text: settingsDialogRoot.assetPackStatus()
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Label {
                objectName: "assetPackErrorLabel"
                Layout.fillWidth: true
                visible: settingsDialogRoot.ctrl && String(settingsDialogRoot.ctrl.assetPackError).length > 0
                text: settingsDialogRoot.w("settings_assets_invalid", "Selected folder is not a usable fish asset pack.")
                color: Theme.down
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "assetPackChooseButton"
                    text: settingsDialogRoot.w("settings_assets_choose", "Choose folder…")
                    onClicked: assetPackFolderDialog.open()
                }
                ActionButton {
                    objectName: "assetPackClearButton"
                    text: settingsDialogRoot.w("settings_assets_clear", "Clear path")
                    enabled: settingsDialogRoot.ctrl
                             ? (String(settingsDialogRoot.ctrl.assetPackDir).length > 0
                                || String(settingsDialogRoot.ctrl.assetPackError).length > 0)
                             : false
                    onClicked: if (settingsDialogRoot.ctrl) settingsDialogRoot.ctrl.setAssetPackDir("")
                }
            }
            FolderDialog {
                id: assetPackFolderDialog
                objectName: "assetPackFolderDialog"
                title: settingsDialogRoot.w("settings_assets_choose", "Choose folder…")
                onAccepted: if (settingsDialogRoot.ctrl)
                    settingsDialogRoot.ctrl.setAssetPackFolder(selectedFolder)
            }
        }
    }
}
