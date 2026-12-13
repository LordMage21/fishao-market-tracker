import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ApplicationWindow {
    id: window
    // Context properties are not visible as bare names inside child object scopes.
    readonly property var ctrl: market
    width: Screen.desktopAvailableWidth > 0 ? Math.min(1180, Math.max(640, Screen.desktopAvailableWidth - 16)) : 1180
    height: Screen.desktopAvailableHeight > 0 ? Math.min(720, Math.max(420, Screen.desktopAvailableHeight - 16)) : 720
    minimumWidth: Screen.desktopAvailableWidth > 0 ? Math.min(900, Math.max(600, Screen.desktopAvailableWidth - 16)) : 900
    minimumHeight: Screen.desktopAvailableHeight > 0 ? Math.min(540, Math.max(380, Screen.desktopAvailableHeight - 16)) : 540
    visible: true
    title: market.detailId >= 0
           ? "#" + market.detailId + "  " + market.fishName + " — FISHAO Market"
           : "FISHAO Market"
    color: Theme.ground

    Binding {
        target: Theme
        property: "mode"
        value: window.ctrl && window.ctrl.themeName ? window.ctrl.themeName : "alpine_lake"
    }

    palette {
        window: Theme.ground
        windowText: Theme.ink
        base: Theme.inputBg
        alternateBase: Theme.surface
        text: Theme.ink
        button: Theme.surface
        buttonText: Theme.ink
        brightText: Theme.primaryText
        highlight: Theme.teal
        highlightedText: Theme.primaryText
        placeholderText: Theme.muted
        mid: Theme.line
        dark: Theme.ground
        light: Theme.paper
        toolTipBase: Theme.paper
        toolTipText: Theme.ink
    }

    function focusSearch() {
        catalog.focusSearch()
    }

    Shortcut { sequence: "Esc"; context: Qt.ApplicationShortcut; onActivated: market.closeDetail() }
    Shortcut { sequence: "Ctrl+F"; onActivated: window.focusSearch() }

    Connections {
        target: market
        function onDetailClosed() {
            catalog.restoreAnchor(catalog.returnAnchor)
            catalog.returnAnchor = null
            catalog.focusList()
        }
    }

    header: Rectangle {
        implicitHeight: 74
        color: Theme.headerBg
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.line }
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 20; anchors.rightMargin: 14
            spacing: 10
            Image {
                source: "../assets/app-icon.png"
                Layout.preferredWidth: 28; Layout.preferredHeight: 28
                Layout.alignment: Qt.AlignVCenter
                fillMode: Image.PreserveAspectFit
                smooth: true
                asynchronous: true
            }
            ColumnLayout {
                spacing: 0
                Label {
                    text: "FISHAO Market"
                    color: Theme.headerInk; font.pixelSize: 21; font.weight: Font.DemiBold
                }
                Label {
                    text: market.words.subtitle
                    color: Theme.headerMuted; font.pixelSize: 12
                }
            }
            Label {
                text: market.words.local
                color: Theme.headerAccent; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                id: hudToggle
                objectName: "hudToggle"
                text: market.shopHud.buttonText
                hint: market.words.hud_button_hint.replace("{hotkey}", market.shopHud.hotkeyText)
                onDark: Theme.headerOnDark && !market.shopHud.enabled
                primary: market.shopHud.scanning
                enabled: market.ready
                onClicked: market.shopHud.toggle()
            }
            Rectangle {
                id: hudHotkeyBadge
                objectName: "hudHotkeyBadge"
                visible: market.shopHud.hotkeyText.length > 0
                Layout.alignment: Qt.AlignVCenter
                implicitHeight: 28
                implicitWidth: hotkeyLabel.implicitWidth + 18
                radius: 6
                color: market.shopHud.scanning ? Theme.teal : (market.shopHud.enabled ? Theme.headerBadgeActiveBg : Theme.headerBadgeBg)
                border.width: 1
                border.color: market.shopHud.enabled ? Theme.headerBadgeBorder : Theme.headerButtonBorder
                Accessible.role: Accessible.StaticText
                Accessible.name: (market.words.hud_shortcut_hint || "").replace("{hotkey}", market.shopHud.hotkeyText)
                Label {
                    id: hotkeyLabel
                    anchors.centerIn: parent
                    text: market.shopHud.hotkeyText
                    color: market.shopHud.scanning ? Theme.primaryText : Theme.headerBadgeText
                    font.pixelSize: 12
                    font.bold: true
                }
                HoverHandler { id: hotkeyHover }
                ToolTip.visible: hotkeyHover.hovered
                ToolTip.delay: 400
                ToolTip.text: (market.words.hud_shortcut_hint || "").replace("{hotkey}", market.shopHud.hotkeyText)
            }
            ActionButton {
                text: market.words.data_menu + "  ▾"
                onDark: Theme.headerOnDark
                enabled: market.ready && !market.busy
                onClicked: dataMenu.popup()
            }
            Menu {
                id: dataMenu
                y: window.header.height
                MenuItem { text: market.words.export; onTriggered: exportDialog.open() }
                MenuItem { text: market.words.restore; onTriggered: restoreDialog.open() }
                MenuSeparator {}
                MenuItem { text: market.words.tracker_csv; onTriggered: csvDialog.open() }
                MenuItem {
                    objectName: "trackerOpen"
                    text: market.words.tracker_open
                    enabled: market.ready && !market.busy
                    onTriggered: trackerDialog.open()
                }
                MenuSeparator {}
                MenuItem {
                    text: market.words.manual_button
                    enabled: market.selectedId >= 0
                    onTriggered: manualDialog.open()
                }
                MenuSeparator {}
                MenuItem {
                    text: market.words.sync
                    enabled: market.ready && !market.busy
                    onTriggered: syncDialog.open()
                }
            }
            ToolButton {
                id: settingsButton
                objectName: "settingsButton"
                Layout.alignment: Qt.AlignVCenter
                implicitWidth: 38
                implicitHeight: 38
                hoverEnabled: true
                Accessible.name: window.ctrl && window.ctrl.words ? (window.ctrl.words.settings_title || "Settings") : "Settings"
                ToolTip.delay: 400
                ToolTip.visible: hovered
                ToolTip.text: window.ctrl && window.ctrl.words ? (window.ctrl.words.settings_hint || "") : ""
                onClicked: settingsDialog.open()
                contentItem: Canvas {
                    id: gearIcon
                    width: 24
                    height: 24
                    anchors.centerIn: parent
                    Component.onCompleted: requestPaint()
                    Connections {
                        target: Theme
                        function onModeChanged() { gearIcon.requestPaint() }
                    }
                    onPaint: {
                        const ctx = getContext("2d")
                        ctx.clearRect(0, 0, width, height)
                        const cx = width / 2, cy = height / 2
                        ctx.fillStyle = Theme.headerInk
                        for (let i = 0; i < 8; i++) {
                            ctx.save()
                            ctx.translate(cx, cy)
                            ctx.rotate(i * Math.PI / 4)
                            ctx.fillRect(-2.2, -11, 4.4, 6)
                            ctx.restore()
                        }
                        ctx.beginPath()
                        ctx.arc(cx, cy, 8, 0, Math.PI * 2)
                        ctx.fill()
                        ctx.globalCompositeOperation = "destination-out"
                        ctx.beginPath()
                        ctx.arc(cx, cy, 3.6, 0, Math.PI * 2)
                        ctx.fill()
                        ctx.globalCompositeOperation = "source-over"
                    }
                }
                background: Rectangle {
                    radius: 7
                    color: settingsButton.hovered ? Theme.headerButtonHover : Theme.headerButtonBg
                    border.color: Theme.headerButtonBorder
                    border.width: 1
                }
            }
            ComboBox {
                id: languageBox
                objectName: "languageBox"
                // Keep the currently selected language at the top of the popup.
                model: market.language === "en" ? ["English", "Čeština"] : ["Čeština", "English"]
                currentIndex: 0
                implicitWidth: 118
                onActivated: index => {
                    if (index === 0)
                        return
                    market.setLanguage(market.language === "en" ? "cs" : "en")
                }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 14
        spacing: 12

        Item {
            Layout.fillWidth: true; Layout.fillHeight: true
            CatalogPane {
                id: catalog
                anchors.fill: parent
                visible: market.detailId < 0
                market: window.ctrl
                onCustomEstimateRequested: customDialog.open()
            }
            // The fish detail is a page in this window, not a separate popup.
            DetailPane {
                id: detailPage
                anchors.fill: parent
                visible: market.detailId >= 0
                market: window.ctrl
            }
        }
    }

    footer: Rectangle {
        implicitHeight: 34
        color: Theme.footerBg
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 16; anchors.rightMargin: 16
            spacing: 14
            Label {
                Layout.fillWidth: true
                text: market.status
                color: market.failed ? Theme.danger : Theme.muted
                font.pixelSize: 12
                elide: Text.ElideRight
            }
            Label {
                objectName: "hudStatusLabel"
                visible: market.shopHud.enabled || market.shopHud.statusText.indexOf(":") >= 0
                text: market.shopHud.statusText
                color: market.shopHud.shopOpen ? Theme.up
                     : market.shopHud.scanning ? Theme.teal : Theme.muted
                font.pixelSize: 12
                font.weight: Font.Medium
            }
            Label {
                text: market.sourceLine
                color: Theme.muted
                font.pixelSize: 12
            }
        }
    }

    FileDialog {
        id: exportDialog
        fileMode: FileDialog.SaveFile
        defaultSuffix: ".json"
        nameFilters: [market.words.backups + " (*.json)"]
        onAccepted: market.fileAction("export", selectedFile)
    }
    FileDialog {
        id: restoreDialog
        fileMode: FileDialog.OpenFile
        nameFilters: [market.words.backups + " (*.json)"]
        property url chosen: ""
        onAccepted: { chosen = selectedFile; confirmRestore.open() }
    }
    FileDialog {
        id: csvDialog
        fileMode: FileDialog.OpenFile
        nameFilters: [market.words.tracker_csv_type + " (*.csv)"]
        onAccepted: market.fileAction("csv", selectedFile)
    }

    Dialog {
        id: confirmRestore
        title: market.words.restore_title
        modal: true
        anchors.centerIn: Overlay.overlay
        standardButtons: Dialog.Yes | Dialog.No
        onAccepted: market.fileAction("restore", restoreDialog.chosen)
        Label { text: market.words.restore_confirm; wrapMode: Text.Wrap; width: 360 }
    }

    Dialog {
        id: manualDialog
        title: market.words.manual_title
        modal: true
        width: 400
        anchors.centerIn: Overlay.overlay
        onOpened: {
            dayField.text = market.tradeDay()
            priceField.text = ""
            replaceBox.checked = false
            priceField.forceActiveFocus()
        }
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                text: "#" + market.selectedId + "  " + market.fishName
                    + " · " + (market.variant === 0 ? market.words.regular : market.words.shiny)
                font.weight: Font.DemiBold; color: Theme.ink
            }
            Label { text: market.words.manual_day; color: Theme.muted; font.pixelSize: 12 }
            TextField { id: dayField; Layout.fillWidth: true; placeholderText: "2026-11-26" }
            Label { text: market.words.manual_price; color: Theme.muted; font.pixelSize: 12 }
            TextField {
                id: priceField; Layout.fillWidth: true
                inputMethodHints: Qt.ImhDigitsOnly
                validator: IntValidator { bottom: 1; top: 1000000000 }
            }
            CheckBox { id: replaceBox; text: market.words.manual_allow; font.pixelSize: 12 }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.save; primary: true
                    onClicked: { market.manual(dayField.text, priceField.text, replaceBox.checked); manualDialog.close() }
                }
                ActionButton {
                    text: market.words.cancel
                    onClicked: manualDialog.close()
                }
            }
        }
    }
    Dialog {
        id: customDialog
        objectName: "customDialog"
        title: market.words.custom_estimate_title
        modal: true
        width: 470
        anchors.centerIn: Overlay.overlay
        function number(field) {
            return Number(field.text.replace(",", "."))
        }
        function load(config) {
            factorField.text = config["global"].toString()
            base1Field.text = config.base[0].toString()
            base2Field.text = config.base[1].toString()
            base3Field.text = config.base[2].toString()
            base4Field.text = config.base[3].toString()
            base5Field.text = config.base[4].toString()
            stepField.text = config["level_step"].toString()
            rangeField.text = config["range"].toString()
            shinyField.text = config["shiny_factor"].toString()
            monsterField.text = config["monster_factor"].toString()
        }
        onOpened: {
            load(market.customConfig)
            resetNote.visible = false
        }
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                Layout.fillWidth: true
                text: market.words.custom_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            Label {
                id: resetNote
                Layout.fillWidth: true
                visible: false
                text: market.words.custom_restored
                color: Theme.teal; font.pixelSize: 12; font.weight: Font.DemiBold
            }
            GridLayout {
                Layout.fillWidth: true
                columns: 2; columnSpacing: 12; rowSpacing: 6
                Label { text: market.words.custom_factor }
                TextField {
                    id: factorField; objectName: "customFactor"
                    Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_base.replace("{stars}", "1") }
                TextField {
                    id: base1Field; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_base.replace("{stars}", "2") }
                TextField {
                    id: base2Field; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_base.replace("{stars}", "3") }
                TextField {
                    id: base3Field; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_base.replace("{stars}", "4") }
                TextField {
                    id: base4Field; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_base.replace("{stars}", "5") }
                TextField {
                    id: base5Field; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_level_step }
                TextField {
                    id: stepField; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                }
                Label { text: market.words.custom_range }
                TextField {
                    id: rangeField; Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 1; top: 1000 }
                }
                Item {
                    Layout.columnSpan: 2
                    Layout.fillWidth: true
                    Layout.preferredHeight: 12
                }
                Label { text: market.words.custom_shiny_factor }
                TextField {
                    id: shinyField; objectName: "customShinyFactor"
                    Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 1; top: 1000 }
                }
                Label { text: market.words.custom_monster_factor }
                TextField {
                    id: monsterField; objectName: "customMonsterFactor"
                    Layout.fillWidth: true
                    validator: DoubleValidator { bottom: 1; top: 1000 }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                ActionButton {
                    objectName: "customReset"
                    text: market.words.reset_default
                    onClicked: {
                        market.resetCustomEstimate()
                        customDialog.load(market.customDefaults)
                        resetNote.visible = true
                    }
                }
                ActionButton {
                    objectName: "exceptionsManage"
                    text: market.words.exception_manage
                    onClicked: exceptionsDialog.open()
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.cancel
                    onClicked: customDialog.close()
                }
                ActionButton {
                    text: market.words.save; primary: true
                    onClicked: {
                        if (market.saveCustomEstimate(
                                customDialog.number(factorField),
                                customDialog.number(base1Field),
                                customDialog.number(base2Field),
                                customDialog.number(base3Field),
                                customDialog.number(base4Field),
                                customDialog.number(base5Field),
                                customDialog.number(stepField),
                                customDialog.number(rangeField),
                                customDialog.number(shinyField),
                                customDialog.number(monsterField))) {
                            customDialog.close()
                        }
                    }
                }
            }
        }
    }

    Dialog {
        id: exceptionsDialog
        objectName: "exceptionsDialog"
        title: market.words.exception_title
        modal: true
        width: 720
        height: 520
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Label {
                    Layout.fillWidth: true
                    text: market.words.exception_note
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
                ActionButton {
                    objectName: "exceptionAdd"
                    text: market.words.exception_add
                    primary: true
                    onClicked: exceptionEditor.openFor(-1)
                }
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: Theme.surface
                radius: 6
                ListView {
                    id: exceptionList
                    anchors.fill: parent
                    anchors.margins: 6
                    clip: true
                    model: market.estimateExceptions
                    delegate: RowLayout {
                        width: ListView.view.width
                        spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            Label {
                                text: modelData.name + "  #" + modelData.fishId
                                color: Theme.ink
                                font.weight: Font.DemiBold
                            }
                            Label {
                                Layout.fillWidth: true
                                text: modelData.summary
                                color: Theme.muted
                                font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: text.length > 0
                                text: modelData.description
                                color: Theme.muted
                                font.pixelSize: 12
                                wrapMode: Text.Wrap
                            }
                        }
                        Label {
                            text: modelData.custom ? market.words.exception_custom
                                  : modelData.builtin ? market.words.exception_system : ""
                            color: modelData.custom ? Theme.blue : Theme.violet
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }
                        ActionButton {
                            text: market.words.exception_edit
                            onClicked: exceptionEditor.openFor(modelData.fishId)
                        }
                        ActionButton {
                            text: modelData.builtin ? market.words.exception_reset : market.words.exception_delete
                            visible: modelData.custom
                            onClicked: market.deleteEstimateException(modelData.fishId)
                        }
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                visible: exceptionList.count === 0
                text: market.words.exception_empty
                color: Theme.muted
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.close
                    onClicked: exceptionsDialog.close()
                }
            }
        }
    }

    Dialog {
        id: exceptionEditor
        objectName: "exceptionEditor"
        title: market.words.exception_title
        modal: true
        width: exceptionEditor.fishId < 0 ? 620 : 840
        height: exceptionEditor.fishId < 0 ? 240 : 640
        Behavior on width { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        Behavior on height { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        anchors.centerIn: Overlay.overlay
        property int fishId: -1
        property var info: ({})
        property var words: market.words
        property bool loading: false
        property bool choosing: false
        property string selectedLabel: ""
        property int ratingValue: 0
        property bool ratingInherited: true

        function number(field) {
            return Number(field.text.replace(",", "."))
        }
        function fmt(value) {
            return Number(value).toString().replace(".", ",")
        }
        function norm(text) {
            return text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        }
        function defaultText(value, suffix) {
            return words.exception_default.replace("{value}", value + (suffix || ""))
        }
        function draft() {
            var d = {}
            d.description = exDescriptionField.text
            if (!ratingInherited) d.rating = ratingValue
            if (!exBaseField.inherited) d.base = exBaseField.number()
            if (!exFactorField.inherited) d.factor = exFactorField.number()
            if (!exLevelField.inherited) d.level = parseInt(exLevelField.text())
            if (!exBaitsField.inherited) d.baits = exBaitsField.text()
            if (!exRangeField.inherited) d.range = exRangeField.number()
            if (!exShinyField.inherited) d.shiny = exShinyField.number()
            return d
        }
        function changed() {
            if (loading || fishId < 0) return
            var preview = market.exceptionPreview(fishId, draft())
            if (!preview.after) {
                exPreviewBeforeRegular.text = ""
                exPreviewBeforeShiny.text = ""
                exPreviewAfterRegular.text = ""
                exPreviewAfterShiny.text = ""
                return
            }
            exPreviewBeforeRegular.text = words.regular + ": " + preview.before
            exPreviewBeforeShiny.text = words.shiny + ": " + preview.shinyBefore
            exPreviewAfterRegular.text = words.regular + ": " + preview.after
            exPreviewAfterShiny.text = words.shiny + ": " + preview.shinyAfter
        }
        function setBaseDefault() {
            var base = market.customConfig.base[ratingValue - 1]
            exBaseField.setDefault(fmt(base), defaultText(fmt(base)))
        }
        function chooseRating(value) {
            ratingValue = value
            ratingInherited = false
            setBaseDefault()
            exBaseField.resetToDefault()
            changed()
        }
        function resetRating() {
            ratingInherited = true
            ratingValue = info.ratingDefault
            setBaseDefault()
            changed()
        }
        function loadFish(id) {
            loading = true
            fishId = id
            choosing = false
            if (id < 0) {
                info = ({})
                selectedLabel = ""
                exFishField.text = ""
                ratingValue = 0
                ratingInherited = true
                exForm.visible = false
                exBuiltinNote.text = ""
                exBuiltinNote.visible = false
                exBadge.text = ""
                exBadge.visible = false
                exDeleteUser.visible = false
                exPreviewBeforeRegular.text = ""
                exPreviewBeforeShiny.text = ""
                exPreviewAfterRegular.text = ""
                exPreviewAfterShiny.text = ""
                loading = false
                return
            }
            info = market.exceptionFor(id)
            exForm.visible = true
            selectedLabel = info.name + "  #" + id
            exFishField.text = selectedLabel
            ratingInherited = info.ratingMode === "default"
            ratingValue = ratingInherited ? info.ratingDefault : info.rating
            exBaseField.setState(info.baseMode === "default", fmt(info.base),
                                 defaultText(fmt(info.baseDefault)))
            exFactorField.setState(info.factorMode === "default", fmt(info.factor),
                                   defaultText(fmt(info.factorDefault), "\u00d7"))
            exLevelField.setState(info.levelMode === "default", fmt(info.level),
                                  defaultText(fmt(info.levelDefault)))
            exBaitsField.setState(info.baitsMode === "default", info.baits,
                                  defaultText(info.baitsDefault.length ? info.baitsDefault : words.exception_none))
            exRangeField.setState(info.rangeMode === "default", fmt(info.range),
                                  defaultText(fmt(info.rangeDefault), "\u00d7"))
            exShinyField.setState(info.shinyMode === "default", fmt(info.shiny),
                                  defaultText(fmt(info.shinyDefault), "\u00d7"))
            exDescriptionField.text = info.description
            exBuiltinNote.text = info.builtinDescription
            exBuiltinNote.visible = info.builtinDescription.length > 0
            exDeleteUser.visible = info.hasUser
            exDeleteUser.text = info.builtin ? words.exception_reset : words.exception_delete
            exBadge.text = info.hasUser ? words.exception_custom
                        : info.builtin ? words.exception_system : ""
            exBadge.visible = exBadge.text.length > 0
            loading = false
            changed()
        }
        function beginChange() {
            choosing = true
            exFishField.text = ""
            exFishField.forceActiveFocus()
            fishPopup.open()
        }
        function openFor(id) {
            loadFish(id)
            if (id < 0) {
                choosing = true
                exFishField.text = ""
            }
            open()
            if (id < 0) fishPopup.open()
        }
        onOpened: {
            if (fishId < 0) beginChange()
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                TextField {
                    id: exFishField
                    objectName: "exceptionSearch"
                    Layout.fillWidth: true
                    implicitHeight: 38
                    leftPadding: 12
                    rightPadding: 34
                    font.pixelSize: 14
                    color: Theme.ink
                    readOnly: !exceptionEditor.choosing
                    placeholderText: market.words.exception_search
                    placeholderTextColor: Theme.muted
                    selectByMouse: true
                    background: Rectangle {
                        color: Theme.inputBg
                        radius: 7
                        border.color: exFishField.activeFocus ? Theme.accent : Theme.inputBorder
                        border.width: exFishField.activeFocus ? 2 : 1
                    }
                    onTextEdited: {
                        if (exceptionEditor.choosing) fishPopup.open()
                    }
                    TapHandler {
                        enabled: !exceptionEditor.choosing && exceptionEditor.fishId >= 0
                        onTapped: exceptionEditor.beginChange()
                    }
                }
                Label {
                    id: exBadge
                    visible: false
                    color: Theme.violet
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }
            Popup {
                id: fishPopup
                objectName: "exceptionFishPopup"
                parent: exFishField
                x: 0
                y: exFishField.height + 4
                width: exFishField.width
                height: 388
                padding: 0
                modal: false
                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                background: Rectangle {
                    color: Theme.paper
                    border.color: Theme.line
                    radius: 7
                }
                onClosed: {
                    if (exceptionEditor.choosing && exceptionEditor.fishId >= 0) {
                        exceptionEditor.choosing = false
                        exFishField.text = exceptionEditor.selectedLabel
                    }
                }
                contentItem: ListView {
                    id: fishList
                    clip: true
                    model: market.exceptionFishOptions
                    delegate: Item {
                        property bool match: exFishField.text.length === 0 ||
                            modelData.search.indexOf(exceptionEditor.norm(exFishField.text).replace("#", "")) >= 0
                        width: fishList.width
                        height: match ? 38 : 0
                        visible: match
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 12
                            Label {
                                Layout.fillWidth: true
                                text: modelData.name + "  #" + modelData.fishId
                                color: Theme.ink
                                font.pixelSize: 14
                                elide: Text.ElideRight
                            }
                            Label {
                                text: modelData.builtin ? market.words.exception_system
                                      : modelData.custom ? market.words.exception_custom : ""
                                color: modelData.builtin ? Theme.violet : Theme.blue
                                font.pixelSize: 11
                                font.weight: Font.DemiBold
                            }
                        }
                        MouseArea {
                            anchors.fill: parent
                            onClicked: {
                                exceptionEditor.loadFish(modelData.fishId)
                                fishPopup.close()
                            }
                        }
                    }
                }
            }
            Label {
                id: exBuiltinNote
                objectName: "exceptionBuiltinNote"
                Layout.fillWidth: true
                visible: false
                color: Theme.violet
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ColumnLayout {
                id: exForm
                objectName: "exceptionForm"
                Layout.fillWidth: true
                visible: false
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_rating; color: Theme.muted; font.pixelSize: 13 }
                        RowLayout {
                            spacing: 6
                            EditableStars {
                                id: exRatingStars
                                objectName: "exceptionRating"
                                rating: exceptionEditor.ratingValue
                                linked: exBaseField.inherited
                                onChosen: exceptionEditor.chooseRating(rating)
                            }
                            ToolButton {
                                objectName: "exceptionRatingReset"
                                implicitWidth: 32
                                implicitHeight: 32
                                text: "\u21BA"
                                font.pixelSize: 16
                                enabled: !exceptionEditor.ratingInherited
                                ToolTip.visible: hovered
                                ToolTip.text: exceptionEditor.defaultText(
                                    exceptionEditor.fmt(exceptionEditor.info.ratingDefault), "\u2605")
                                onClicked: exceptionEditor.resetRating()
                                background: Rectangle {
                                    radius: width / 2
                                    color: !parent.enabled ? "transparent"
                                         : parent.hovered ? Theme.mint : Theme.paper
                                    border.color: parent.enabled ? Theme.accent : Theme.line
                                    border.width: 1
                                }
                            }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_base_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exBaseField
                            Layout.fillWidth: true
                            objectName: "exceptionBase"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }
                Label {
                    id: exBaseLinkNote
                    Layout.fillWidth: true
                    visible: !exBaseField.inherited
                    text: market.words.exception_unlinked
                    color: Theme.blue
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_factor; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exFactorField
                            Layout.fillWidth: true
                            objectName: "exceptionFactor"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_level_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exLevelField
                            Layout.fillWidth: true
                            objectName: "exceptionLevel"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_baits; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exBaitsField
                            Layout.fillWidth: true
                            objectName: "exceptionBaits"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_range_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exRangeField
                            Layout.fillWidth: true
                            objectName: "exceptionRange"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: market.words.exception_shiny_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exShinyField
                            Layout.fillWidth: true
                            objectName: "exceptionShiny"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    Label { text: market.words.exception_description; color: Theme.muted; font.pixelSize: 13 }
                    TextArea {
                        id: exDescriptionField
                        Layout.fillWidth: true
                        Layout.preferredHeight: 54
                        placeholderText: market.words.exception_description_hint
                        wrapMode: TextArea.Wrap
                        font.pixelSize: 13
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 96
                        radius: 8
                        color: Theme.surface
                        border.color: Theme.line
                        border.width: 1
                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 2
                            Label {
                                text: market.words.exception_preview_before
                                color: Theme.muted
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewBeforeRegular
                                objectName: "exceptionPreviewBefore"
                                color: Theme.ink
                                font.pixelSize: 16
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewBeforeShiny
                                color: Theme.muted
                                font.pixelSize: 13
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 96
                        radius: 8
                        color: Theme.mint
                        border.color: Theme.accent
                        border.width: 1
                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 2
                            Label {
                                text: market.words.exception_preview_after
                                color: Theme.teal
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewAfterRegular
                                objectName: "exceptionPreviewAfter"
                                color: Theme.ink
                                font.pixelSize: 16
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewAfterShiny
                                color: Theme.muted
                                font.pixelSize: 13
                            }
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                ActionButton {
                    id: exDeleteUser
                    objectName: "exceptionDelete"
                    text: market.words.exception_delete
                    visible: false
                    onClicked: {
                        market.deleteEstimateException(exceptionEditor.fishId)
                        exceptionEditor.close()
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.cancel
                    onClicked: exceptionEditor.close()
                }
                ActionButton {
                    objectName: "exceptionSave"
                    text: market.words.save
                    primary: true
                    enabled: exceptionEditor.fishId >= 0
                    onClicked: {
                        if (market.saveEstimateException(exceptionEditor.fishId, exceptionEditor.draft()))
                            exceptionEditor.close()
                    }
                }
            }
        }
    }

    Dialog {
        id: syncDialog
        objectName: "syncDialog"
        title: market.words.sync_title
        modal: true
        width: 440
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                Layout.fillWidth: true
                text: market.words.sync_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            CheckBox {
                id: syncNewFish
                objectName: "syncNewFish"
                text: market.words.sync_new_fish
                checked: true
            }
            CheckBox {
                id: syncUpdateFish
                objectName: "syncUpdateFish"
                text: market.words.sync_update_fish
                checked: false
            }
            Label {
                objectName: "syncCooldown"
                Layout.fillWidth: true
                visible: market.wikiCooldown > 0
                text: market.words.sync_wait.replace("{seconds}", market.wikiCooldown)
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.cancel
                    onClicked: syncDialog.close()
                }
                ActionButton {
                    objectName: "syncStart"
                    text: market.words.sync_start
                    primary: true
                    enabled: (syncNewFish.checked || syncUpdateFish.checked) && market.ready
                             && !market.busy && market.wikiCooldown === 0
                    onClicked: {
                        market.syncCatalog(syncNewFish.checked, syncUpdateFish.checked)
                        syncDialog.close()
                    }
                }
            }
        }
    }

    Dialog {
        id: trackerDialog
        objectName: "trackerDialog"
        title: market.words.tracker_title
        modal: true
        width: 440
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                Layout.fillWidth: true
                text: market.words.tracker_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            CheckBox {
                id: trackerHistory
                objectName: "trackerHistory"
                text: market.words.tracker_history
                checked: true
            }
            CheckBox {
                id: trackerEstimates
                objectName: "trackerEstimates"
                text: market.words.tracker_estimates
                checked: true
            }
            Label {
                objectName: "trackerCooldown"
                Layout.fillWidth: true
                visible: market.trackerCooldown > 0
                text: market.words.tracker_wait.replace("{seconds}", market.trackerCooldown)
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: market.words.cancel
                    onClicked: trackerDialog.close()
                }
                ActionButton {
                    objectName: "trackerStart"
                    text: market.words.tracker_start
                    primary: true
                    enabled: (trackerHistory.checked || trackerEstimates.checked) && market.ready
                             && !market.busy && market.trackerCooldown === 0
                    onClicked: {
                        market.loadTracker(trackerHistory.checked, trackerEstimates.checked)
                        trackerDialog.close()
                    }
                }
            }
        }
    }

    SettingsDialog {
        id: settingsDialog
        ctrl: window.ctrl
    }

    ShopHudWindow {
        id: shopHudWindow
        market: window.ctrl
    }
}
