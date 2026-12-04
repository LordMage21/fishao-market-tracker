import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ApplicationWindow {
    id: window
    // Context properties are not visible as bare names inside child object scopes.
    readonly property var ctrl: market
    width: 1180; height: 720
    minimumWidth: 900; minimumHeight: 540
    visible: true
    title: market.detailId >= 0
           ? "#" + market.detailId + "  " + market.fishName + " — FISHAO Market"
           : "FISHAO Market"
    color: Theme.ground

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
        color: Theme.ocean
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 20; anchors.rightMargin: 14
            spacing: 10
            ColumnLayout {
                spacing: 0
                Label {
                    text: "FISHAO Market"
                    color: "white"; font.pixelSize: 21; font.weight: Font.DemiBold
                }
                Label {
                    text: market.words.subtitle
                    color: "#b8d2cd"; font.pixelSize: 12
                }
            }
            Label {
                text: market.words.local
                color: "#9fe3d2"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                id: hudToggle
                objectName: "hudToggle"
                text: market.shopHud.buttonText
                hint: market.words.hud_button_hint.replace("{hotkey}", market.shopHud.hotkeyText)
                onDark: !market.shopHud.enabled
                primary: market.shopHud.scanning
                enabled: market.ready
                onClicked: market.shopHud.toggle()
            }
            ActionButton {
                text: market.words.data_menu + "  ▾"
                onDark: true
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
        color: "#e4edea"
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
            Label {
                Layout.fillWidth: true
                text: market.words.exception_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                color: "#f2f7f5"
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
                            text: modelData.builtin ? market.words.exception_system : market.words.exception_custom
                            color: modelData.builtin ? Theme.violet : Theme.blue
                            font.pixelSize: 11
                            font.weight: Font.DemiBold
                        }
                        ActionButton {
                            text: market.words.exception_edit
                            onClicked: exceptionEditor.openFor(modelData.fishId)
                        }
                        ActionButton {
                            text: market.words.exception_delete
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
                ActionButton {
                    objectName: "exceptionAdd"
                    text: market.words.exception_add
                    primary: true
                    onClicked: exceptionEditor.openFor(-1)
                }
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
        width: 570
        height: 700
        anchors.centerIn: Overlay.overlay
        property int fishId: -1
        property var info: ({})
        property var words: market.words
        property bool loading: false

        function number(field) {
            return Number(field.text.replace(",", "."))
        }
        function fmt(value) {
            return Number(value).toString().replace(".", ",")
        }
        function norm(text) {
            return text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        }
        function draft() {
            var d = {}
            d.description = exDescriptionField.text
            if (!exRatingDefault.checked) d.rating = exRatingBox.currentIndex + 1
            if (!exBaseDefault.checked) d.base = number(exBaseField)
            if (!exFactorDefault.checked) d.factor = number(exFactorField)
            if (!exLevelDefault.checked) d.level = parseInt(exLevelField.text)
            if (!exBaitsDefault.checked) d.baits = exBaitsField.text
            if (!exRangeDefault.checked) d.range = number(exRangeField)
            if (!exShinyDefault.checked) d.shiny = number(exShinyField)
            return d
        }
        function changed() {
            if (loading || fishId < 0) return
            var preview = market.exceptionPreview(fishId, draft())
            if (!preview.after) { exPreviewText.text = ""; return }
            exPreviewText.text = words.exception_preview
                .replace("{default}", preview.default)
                .replace("{before}", preview.before)
                .replace("{after}", preview.after)
                + "\n" + words.exception_preview_shiny
                .replace("{before}", preview.shinyBefore)
                .replace("{after}", preview.shinyAfter)
        }
        function loadFish(id) {
            loading = true
            fishId = id
            if (id < 0) {
                info = ({})
                exNameLabel.text = ""
                exForm.visible = false
                loading = false
                return
            }
            info = market.exceptionFor(id)
            exForm.visible = true
            exNameLabel.text = info.name + "  #" + id
            exRatingDefault.text = info.ratingMode === "default" ? words.exception_default.replace("{value}", fmt(info.ratingDefault) + "★") : "Custom"
            exRatingDefault.checked = info.ratingMode === "default"
            exRatingBox.currentIndex = Math.max(0, info.rating - 1)
            exBaseDefault.text = info.baseMode === "default" ? words.exception_default.replace("{value}", fmt(info.baseDefault)) : "Custom"
            exBaseDefault.checked = info.baseMode === "default"
            exBaseField.text = fmt(info.base)
            exFactorDefault.text = info.factorMode === "default" ? words.exception_default.replace("{value}", fmt(info.factorDefault) + "×") : "Custom"
            exFactorDefault.checked = info.factorMode === "default"
            exFactorField.text = fmt(info.factor)
            exLevelDefault.text = info.levelMode === "default" ? words.exception_default.replace("{value}", fmt(info.levelDefault)) : "Custom"
            exLevelDefault.checked = info.levelMode === "default"
            exLevelField.text = fmt(info.level)
            exBaitsDefault.text = info.baitsMode === "default" ? words.exception_default.replace("{value}", info.baitsDefault.length ? info.baitsDefault : words.exception_none) : "Custom"
            exBaitsDefault.checked = info.baitsMode === "default"
            exBaitsField.text = info.baits
            exRangeDefault.text = info.rangeMode === "default" ? words.exception_default.replace("{value}", fmt(info.rangeDefault) + "×") : "Custom"
            exRangeDefault.checked = info.rangeMode === "default"
            exRangeField.text = fmt(info.range)
            exShinyDefault.text = info.shinyMode === "default" ? words.exception_default.replace("{value}", fmt(info.shinyDefault) + "×") : "Custom"
            exShinyDefault.checked = info.shinyMode === "default"
            exShinyField.text = fmt(info.shiny)
            exDescriptionField.text = info.description
            exBuiltinNote.text = info.builtinDescription
            exBuiltinNote.visible = info.builtinDescription.length > 0
            exDeleteUser.visible = info.hasUser
            loading = false
            changed()
        }
        function openFor(id) {
            loadFish(id)
            exSearchField.text = ""
            open()
        }
        onOpened: {
            if (fishId < 0) {
                exSearchField.forceActiveFocus()
                exForm.visible = false
            }
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            Label {
                id: exNameLabel
                Layout.fillWidth: true
                color: Theme.ink
                font.weight: Font.DemiBold
            }
            RowLayout {
                Layout.fillWidth: true
                visible: exceptionEditor.fishId < 0
                TextField {
                    id: exSearchField
                    objectName: "exceptionSearch"
                    Layout.fillWidth: true
                    placeholderText: market.words.exception_search
                    onTextChanged: exceptionEditor.changed()
                }
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 150
                visible: exceptionEditor.fishId < 0
                color: "#f2f7f5"
                radius: 6
                ListView {
                    id: fishOptions
                    anchors.fill: parent
                    anchors.margins: 4
                    clip: true
                    model: market.exceptionFishOptions
                    delegate: Item {
                        width: ListView.view.width
                        height: visible ? 34 : 0
                        visible: exSearchField.text.length === 0 ||
                                 modelData.search.indexOf(exceptionEditor.norm(exSearchField.text).replace("#", "")) >= 0
                        Label {
                            anchors.left: parent.left
                            anchors.verticalCenter: parent.verticalCenter
                            text: modelData.name + "  #" + modelData.fishId
                            color: Theme.ink
                        }
                        MouseArea {
                            anchors.fill: parent
                            onClicked: exceptionEditor.loadFish(modelData.fishId)
                        }
                    }
                }
            }
            Label {
                id: exBuiltinNote
                Layout.fillWidth: true
                visible: false
                color: Theme.violet
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ColumnLayout {
                id: exForm
                Layout.fillWidth: true
                visible: false
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_rating; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exRatingDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.ratingDefault) + "?") : "Custom"; exceptionEditor.changed() }
                    }
                    ComboBox {
                        id: exRatingBox
                        Layout.fillWidth: true
                        enabled: !exRatingDefault.checked
                        model: ["1★", "2★", "3★", "4★", "5★"]
                        onActivated: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_base_field; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exBaseDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.baseDefault)) : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exBaseField
                        Layout.fillWidth: true
                        enabled: !exBaseDefault.checked
                        validator: DoubleValidator { bottom: 0.0001; top: 1000000000 }
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_factor; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exFactorDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.factorDefault) + "?") : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exFactorField
                        Layout.fillWidth: true
                        enabled: !exFactorDefault.checked
                        validator: DoubleValidator { bottom: 1; top: 1000000000 }
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_level_field; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exLevelDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.levelDefault)) : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exLevelField
                        Layout.fillWidth: true
                        enabled: !exLevelDefault.checked
                        validator: IntValidator { bottom: 0; top: 100000 }
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_baits; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exBaitsDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", info.baitsDefault.length ? info.baitsDefault : words.exception_none) : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exBaitsField
                        Layout.fillWidth: true
                        enabled: !exBaitsDefault.checked
                        placeholderText: "fish, insects, monster"
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_range_field; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exRangeDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.rangeDefault) + "?") : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exRangeField
                        Layout.fillWidth: true
                        enabled: !exRangeDefault.checked
                        validator: DoubleValidator { bottom: 1; top: 1000 }
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Label { text: market.words.exception_shiny_field; Layout.preferredWidth: 150 }
                    CheckBox {
                        id: exShinyDefault
                        onToggled: { text = checked ? words.exception_default.replace("{value}", fmt(info.shinyDefault) + "?") : "Custom"; exceptionEditor.changed() }
                    }
                    TextField {
                        id: exShinyField
                        Layout.fillWidth: true
                        enabled: !exShinyDefault.checked
                        validator: DoubleValidator { bottom: 1; top: 1000 }
                        onTextChanged: exceptionEditor.changed()
                    }
                }
                Label { text: market.words.exception_description; color: Theme.muted; font.pixelSize: 12 }
                TextArea {
                    id: exDescriptionField
                    Layout.fillWidth: true
                    Layout.preferredHeight: 56
                    placeholderText: market.words.exception_description_hint
                    wrapMode: TextArea.Wrap
                    onTextChanged: exceptionEditor.changed()
                }
                Label {
                    id: exPreviewText
                    Layout.fillWidth: true
                    color: Theme.teal
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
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

    ShopHudWindow {
        id: shopHudWindow
        market: window.ctrl
    }
}
