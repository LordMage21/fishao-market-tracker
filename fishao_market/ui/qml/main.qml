import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import FishaoMarket 1.0

ApplicationWindow {
    id: window
    // Context properties are not visible as bare names inside child object scopes.
    readonly property Market ctrl: market
    // Qt boundary: QVariantMap of localized strings (Market.words), cached for teardown.
    property var cachedWords: ({})
    onCtrlChanged: { if (ctrl && ctrl.words) cachedWords = ctrl.words }
    Component.onCompleted: { if (ctrl && ctrl.words) cachedWords = ctrl.words }
    // Qt boundary: QVariantMap of localized strings (Market.words).
    readonly property var w: ctrl ? ctrl.words : cachedWords
    // Cached words keep every `w.*` binding evaluable during engine teardown,
    // when the `market` context property has already been cleared to null.
    QtObject {
        id: fallbackHud
        property bool enabled: false
        property bool scanning: false
        property bool shopOpen: false
        property int hudOpacity: 100
        property string buttonText: ""
        property string hotkeyText: ""
        property string statusText: ""
        property string diagnosticsText: ""
        property string hudStyle: "side_panel"
        function toggle() {}
    }
    // Qt boundary: polymorphic QObject - Market.shopHud (HudService) or the local fallback.
    readonly property var hud: ctrl ? ctrl.shopHud : fallbackHud
    readonly property Catalog cat: ctrl ? ctrl.catalog : null
    // Qt boundary: QVariantMap of statistic values from Market.detailStats.
    readonly property var stats: ctrl ? ctrl.detailStats : ({})
    readonly property int marketDetailId: ctrl ? ctrl.detailId : -1
    readonly property string marketFishName: ctrl ? ctrl.fishName : ""
    readonly property string marketOtherName: ctrl ? ctrl.otherName : ""
    readonly property bool marketReady: ctrl ? ctrl.ready : false
    readonly property bool marketBusy: ctrl ? ctrl.busy : false
    readonly property bool marketFailed: ctrl ? ctrl.failed : false
    readonly property string marketStatus: ctrl ? ctrl.status : ""
    readonly property string marketSourceLine: ctrl ? ctrl.sourceLine : ""
    readonly property string marketVersion: ctrl ? ctrl.appVersion : ""
    readonly property int marketVariant: ctrl ? ctrl.variant : 0
    readonly property string marketLanguage: ctrl ? ctrl.language : "cs"
    readonly property int marketWikiCooldown: ctrl ? ctrl.wikiCooldown : 0
    readonly property int marketTrackerCooldown: ctrl ? ctrl.trackerCooldown : 0
    readonly property int marketServerSyncCooldown: ctrl ? ctrl.serverSyncCooldown : 0
    readonly property bool marketServerSyncAvailable: ctrl ? ctrl.serverSyncAvailable : false
    readonly property bool marketSyncing: ctrl ? ctrl.syncing : false
    readonly property string marketSyncState: ctrl ? ctrl.syncState : "idle"
    readonly property string marketSyncLabel: ctrl ? ctrl.syncLabel : ""
    // Qt boundary: QVariantList of QVariantMap rows from Market.estimateExceptions.
    readonly property var marketExceptions: ctrl ? ctrl.estimateExceptions : []
    // Qt boundary: QVariantList of QVariantMap fish options from Market.exceptionFishOptions.
    readonly property var marketExceptionOptions: ctrl ? ctrl.exceptionFishOptions : []
    // Qt boundary: QVariantList of {key, label} maps from Market.baitOptions.
    readonly property var marketBaitOptions: ctrl ? ctrl.baitOptions : []
    // Qt boundary: QVariantList of {key, label, level} maps from Market.locationOptions.
    readonly property var marketLocationOptions: ctrl ? ctrl.locationOptions : []
    // Qt boundary: QVariantMap from Market.customConfig.
    readonly property var marketCustomConfig: ctrl ? ctrl.customConfig : ({})
    // Qt boundary: QVariantMap from Market.customDefaults.
    readonly property var marketCustomDefaults: ctrl ? ctrl.customDefaults : ({})
    // Qt boundary: QVariantList of location multiplier rows from Market.locationFactorRows.
    readonly property var marketLocationFactorRows: ctrl ? ctrl.locationFactorRows : []
    readonly property string marketStatsStart: ctrl ? ctrl.statsStart : ""
    readonly property string marketStatsDefaultDay: ctrl ? ctrl.statsDefaultDay : ""
    readonly property bool marketShowDefaultEstimate: ctrl ? ctrl.showDefaultEstimate : false
    // ISO days compare lexicographically; an empty field is an open bound.
    readonly property bool invalidExportRange: exportFromField.value.length > 0
        && exportToField.value.length > 0
        && exportFromField.value > exportToField.value
    // Shared with the checkbox in the import dialog and the restore confirmation.
    property bool mergeHistory: true
    width: Screen.desktopAvailableWidth > 0 ? Math.min(1180, Math.max(640, Screen.desktopAvailableWidth - 16)) : 1180
    height: Screen.desktopAvailableHeight > 0 ? Math.min(720, Math.max(420, Screen.desktopAvailableHeight - 16)) : 720
    minimumWidth: Screen.desktopAvailableWidth > 0 ? Math.min(900, Math.max(600, Screen.desktopAvailableWidth - 16)) : 900
    minimumHeight: Screen.desktopAvailableHeight > 0 ? Math.min(540, Math.max(380, Screen.desktopAvailableHeight - 16)) : 540
    visible: true
    title: window.marketDetailId >= 0
           ? "#" + window.marketDetailId + "  " + window.marketFishName + " — FISHAO Market"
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
    function anyModalDialogOpen() {
        return settingsDialog.visible || manualDialog.visible || customDialog.visible
            || exceptionsDialog.visible || exceptionEditor.visible || baitPicker.visible
            || locationPicker.visible || zoneGuideDialog.visible
            || syncDialog.visible || trackerDialog.visible || confirmRestore.visible
    }
    function handleEscape() {
        if (settingsDialog.visible && settingsDialog.capturingHotkey) {
            settingsDialog.cancelHotkeyCapture()
            return
        }
        if (window.anyModalDialogOpen())
            return
        if (catalog.anyFilterPopupOpen) {
            catalog.closeFilterPopups()
            return
        }
        if (window.marketDetailId >= 0) {
            if (window.ctrl) window.ctrl.closeDetail()
        } else if (catalog.searchText && catalog.searchText.length > 0) {
            catalog.clearSearch()
        }
    }
    function handleSearchShortcut() {
        if (window.marketDetailId >= 0 && window.ctrl) {
            window.ctrl.closeDetail()
            catalog.focusSearch()
        } else {
            catalog.focusSearch()
        }
    }
    function handleSettingsShortcut() {
        if (!window.anyModalDialogOpen())
            settingsDialog.open()
    }

    Shortcut { objectName: "escapeShortcut"; sequence: "Esc"; context: Qt.ApplicationShortcut; onActivated: window.handleEscape() }
    Shortcut { objectName: "searchShortcut"; sequence: "Ctrl+F"; enabled: !settingsDialog.capturingHotkey; onActivated: window.handleSearchShortcut() }
    Shortcut { objectName: "settingsShortcut"; sequence: "Ctrl+,"; enabled: !settingsDialog.capturingHotkey; onActivated: window.handleSettingsShortcut() }

    Connections {
        target: window.ctrl
        function onLanguageChanged() { if (window.ctrl && window.ctrl.words) window.cachedWords = window.ctrl.words }
        function onDetailClosed() {
            catalog.restoreAnchor(catalog.returnAnchor)
            catalog.returnAnchor = null
            catalog.focusList()
        }
        function onExceptionImportReady(count) {
            exceptionImportConflictDialog.conflictCount = count
            exceptionImportConflictDialog.open()
        }
        function onFileDialogFallbackRequested(action) {
            if (action === "export")
                exportDialog.open()
            else if (action === "export_exceptions")
                exceptionsExportDialog.open()
            else if (action === "exceptions_import")
                exceptionsImportDialog.open()
            else if (action === "restore")
                restoreDialog.open()
            else if (action === "csv")
                csvDialog.open()
        }
        function onRestoreChosen(url) {
            restoreDialog.chosen = url
            confirmRestore.open()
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
                    text: window.w.subtitle
                    color: Theme.headerMuted; font.pixelSize: 12
                }
            }
            Label {
                text: window.w.local
                color: Theme.headerAccent; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                id: hudToggle
                objectName: "hudToggle"
                text: window.hud.buttonText
                hint: (window.w.hud_button_hint || "").replace("{hotkey}", window.hud.hotkeyText)
                onDark: Theme.headerOnDark && !window.hud.enabled
                primary: window.hud.scanning
                enabled: window.marketReady
                onClicked: window.hud.toggle()
            }
            Rectangle {
                id: hudHotkeyBadge
                objectName: "hudHotkeyBadge"
                visible: window.hud.hotkeyText.length > 0
                Layout.alignment: Qt.AlignVCenter
                implicitHeight: 28
                implicitWidth: hotkeyLabel.implicitWidth + 18
                radius: 6
                color: window.hud.scanning ? Theme.teal : (window.hud.enabled ? Theme.headerBadgeActiveBg : Theme.headerBadgeBg)
                border.width: 1
                border.color: window.hud.enabled ? Theme.headerBadgeBorder : Theme.headerButtonBorder
                Accessible.role: Accessible.StaticText
                Accessible.name: (window.w.hud_shortcut_hint || "").replace("{hotkey}", window.hud.hotkeyText)
                Label {
                    id: hotkeyLabel
                    anchors.centerIn: parent
                    text: window.hud.hotkeyText
                    color: window.hud.scanning ? Theme.primaryText : Theme.headerBadgeText
                    font.pixelSize: 12
                    font.bold: true
                }
                HoverHandler { id: hotkeyHover }
                ToolTip.visible: hotkeyHover.hovered
                ToolTip.delay: 400
                ToolTip.text: (window.w.hud_shortcut_hint || "").replace("{hotkey}", window.hud.hotkeyText)
            }
            ActionButton {
                text: window.w.data_menu + "  ▾"
                onDark: Theme.headerOnDark
                enabled: window.marketReady && !window.marketBusy
                onClicked: dataMenu.popup()
            }
            Menu {
                id: dataMenu
                y: window.header.height
                MenuItem {
                    objectName: "serverSyncAction"
                    visible: window.marketServerSyncAvailable
                    height: visible ? implicitHeight : 0
                    text: window.marketServerSyncCooldown > 0
                          ? (window.w.server_sync_wait || "").replace("{seconds}", window.marketServerSyncCooldown)
                          : (window.w.server_sync || "")
                    enabled: window.marketReady && !window.marketSyncing && window.marketServerSyncCooldown === 0
                    onTriggered: if (window.ctrl) window.ctrl.syncServer()
                }
                MenuSeparator {
                    visible: window.marketServerSyncAvailable
                    height: visible ? implicitHeight : 0
                }
                MenuItem { text: window.w.export; onTriggered: exportChoice.open() }
                MenuItem {
                    objectName: "importChoiceOpen"
                    text: window.w.import_data
                    enabled: window.marketReady && !window.marketBusy
                    onTriggered: importChoice.open()
                }
                MenuSeparator {}
                MenuItem { text: window.w.tracker_csv; onTriggered: window.ctrl.pickFile("csv") }
                MenuItem {
                    objectName: "trackerOpen"
                    text: window.w.tracker_open
                    enabled: window.marketReady && !window.marketBusy
                    onTriggered: trackerDialog.open()
                }
                MenuSeparator {}
                MenuItem {
                    text: window.w.sync
                    enabled: window.marketReady && !window.marketBusy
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
                Accessible.name: window.w.language_label || "Language"
                // Keep the currently selected language at the top of the popup.
                model: window.marketLanguage === "en" ? ["English", "Čeština"] : ["Čeština", "English"]
                currentIndex: 0
                implicitWidth: 118
                onActivated: index => {
                    if (index === 0)
                        return
                    window.ctrl.setLanguage(window.marketLanguage === "en" ? "cs" : "en")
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
                visible: window.marketDetailId < 0
                market: window.ctrl
                onCustomEstimateRequested: customDialog.open()
                onExceptionsRequested: exceptionsDialog.open()
                onZoneGuideRequested: section => {
                    var selected = window.cat ? window.cat.locationFilters : []
                    zoneGuideDialog.openGuide(selected, true, "catalog")
                }
            }
            // The fish detail is a page in this window, not a separate popup.
            DetailPane {
                id: detailPage
                anchors.fill: parent
                visible: window.marketDetailId >= 0
                market: window.ctrl
                onAddPriceRequested: (fishId, variant) => {
                    manualDialog.targetFishId = fishId
                    manualDialog.targetVariant = variant
                    manualDialog.mode = "add"
                    manualDialog.open()
                }
                onRemovePriceRequested: (fishId, variant) => {
                    manualDialog.targetFishId = fishId
                    manualDialog.targetVariant = variant
                    manualDialog.mode = "delete"
                    manualDialog.open()
                }
                onEditExceptionRequested: fishId => {
                    exceptionEditor.openFor(fishId)
                }
                onZoneGuideRequested: fishId => {
                    var spots = window.ctrl ? window.ctrl.detailSpotIds : []
                    zoneGuideDialog.openGuide(spots, false, "detail")
                }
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
                text: window.marketStatus
                color: window.marketFailed ? Theme.danger : Theme.muted
                font.pixelSize: 12
                elide: Text.ElideRight
            }
            Label {
                objectName: "hudStatusLabel"
                visible: window.hud.enabled || window.hud.scanning
                text: {
                    var status = window.hud.statusText || ""
                    var diag = window.hud.diagnosticsText || ""
                    return diag && diag !== status ? status + " · " + diag : status
                }
                color: window.hud.shopOpen ? Theme.up
                     : window.hud.scanning ? Theme.teal : Theme.muted
                Accessible.name: window.w.hud_status_label || "Game HUD status"
                font.pixelSize: 12
                font.weight: Font.Medium
            }
            Label {
                objectName: "syncStatusLabel"
                visible: window.marketSyncLabel.length > 0
                text: window.marketSyncLabel
                color: window.marketSyncState === "synced" ? Theme.up
                     : window.marketSyncState === "syncing" ? Theme.teal
                     : window.marketSyncState === "error" ? Theme.danger : Theme.muted
                font.pixelSize: 12
                font.weight: Font.Medium
            }
            Label {
                objectName: "appVersionLabel"
                visible: window.marketVersion.length > 0
                text: "v" + window.marketVersion
                color: Theme.muted
                font.pixelSize: 12
                Accessible.name: "FISHAO Market v" + window.marketVersion
            }
            Label {
                text: window.marketSourceLine
                color: Theme.muted
                font.pixelSize: 12
            }
        }
    }

    FileDialog {
        id: exportDialog
        objectName: "exportDialog"
        fileMode: FileDialog.SaveFile
        defaultSuffix: ".json"
        nameFilters: [window.w.backups + " (*.json)"]
        onAccepted: window.ctrl.fileAction("export", selectedFile)
    }
    FileDialog {
        id: exceptionsExportDialog
        objectName: "exceptionsExportDialog"
        fileMode: FileDialog.SaveFile
        defaultSuffix: ".json"
        nameFilters: [window.w.exception_backup + " (*.json)"]
        onAccepted: window.ctrl.fileAction("export_exceptions", selectedFile)
    }
    FileDialog {
        id: exceptionsImportDialog
        objectName: "exceptionsImportDialog"
        fileMode: FileDialog.OpenFile
        nameFilters: [window.w.exception_backup + " (*.json)"]
        onAccepted: window.ctrl.importExceptions(selectedFile)
    }
    FileDialog {
        id: restoreDialog
        objectName: "restoreDialog"
        fileMode: FileDialog.OpenFile
        nameFilters: [window.w.backups + " (*.json)"]
        property url chosen: ""
        onAccepted: { chosen = selectedFile; confirmRestore.open() }
    }
    FileDialog {
        id: csvDialog
        objectName: "csvDialog"
        fileMode: FileDialog.OpenFile
        nameFilters: [window.w.tracker_csv_type + " (*.csv)"]
        onAccepted: window.ctrl.fileAction("csv", selectedFile)
    }

    Dialog {
        id: exportChoice
        objectName: "exportChoice"
        title: window.w.export_choice_title
        modal: true
        width: 460
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            Label {
                Layout.fillWidth: true
                text: window.w.export_choice_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Label {
                objectName: "exportPricesNote"
                Layout.fillWidth: true
                text: window.w.export_choice_prices_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            RowLayout {
                objectName: "exportRangeRow"
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label {
                        text: window.w.export_from
                        color: Theme.muted
                        font.pixelSize: 12
                    }
                    DayField {
                        id: exportFromField
                        objectName: "exportFromField"
                        buttonObjectName: "exportFromButton"
                        dialogObjectName: "exportFromDialog"
                        Layout.fillWidth: true
                        words: window.w
                        onPicked: day => exportFromField.value = day
                        onCleared: exportFromField.value = ""
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label {
                        text: window.w.export_to
                        color: Theme.muted
                        font.pixelSize: 12
                    }
                    DayField {
                        id: exportToField
                        objectName: "exportToField"
                        buttonObjectName: "exportToButton"
                        dialogObjectName: "exportToDialog"
                        Layout.fillWidth: true
                        words: window.w
                        onPicked: day => exportToField.value = day
                        onCleared: exportToField.value = ""
                    }
                }
            }
            Label {
                objectName: "exportRangeInvalid"
                visible: window.invalidExportRange
                Layout.fillWidth: true
                text: window.w.export_range_invalid
                color: Theme.danger
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ActionButton {
                objectName: "exportPricesChoice"
                Layout.fillWidth: true
                text: window.w.export_choice_prices
                primary: true
                enabled: !window.invalidExportRange
                onClicked: {
                    window.ctrl.setExportRange(exportFromField.value, exportToField.value)
                    exportChoice.close()
                    window.ctrl.pickFile("export")
                }
            }
            Label {
                objectName: "exportExceptionsNote"
                Layout.fillWidth: true
                text: window.w.export_choice_exceptions_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ActionButton {
                objectName: "exportExceptionsChoice"
                Layout.fillWidth: true
                text: window.w.export_choice_exceptions
                onClicked: {
                    exportChoice.close()
                    window.ctrl.pickFile("export_exceptions")
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: exportChoice.close()
                }
            }
        }
    }

    Dialog {
        id: importChoice
        objectName: "importChoice"
        title: window.w.import_choice_title
        modal: true
        width: 460
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent
            spacing: 10
            Label {
                Layout.fillWidth: true
                text: window.w.import_choice_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            Label {
                objectName: "importPricesNote"
                Layout.fillWidth: true
                text: window.w.import_choice_prices_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            CheckBox {
                objectName: "mergeHistoryCheck"
                Layout.fillWidth: true
                text: window.w.import_merge_history
                checked: window.mergeHistory
                onToggled: window.mergeHistory = checked
            }
            ActionButton {
                objectName: "importPricesChoice"
                Layout.fillWidth: true
                text: window.w.import_choice_prices
                primary: true
                onClicked: {
                    importChoice.close()
                    window.ctrl.pickFile("restore")
                }
            }
            Label {
                objectName: "importExceptionsNote"
                Layout.fillWidth: true
                text: window.w.import_choice_exceptions_note
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }
            ActionButton {
                objectName: "importExceptionsChoice"
                Layout.fillWidth: true
                text: window.w.import_choice_exceptions
                onClicked: {
                    importChoice.close()
                    window.ctrl.pickFile("exceptions_import")
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: importChoice.close()
                }
            }
        }
    }

    Dialog {
        id: confirmRestore
        objectName: "confirmRestore"
        title: window.w.restore_title
        modal: true
        width: 400
        anchors.centerIn: Overlay.overlay
        standardButtons: Dialog.Yes | Dialog.No
        onAccepted: window.ctrl.restoreBackup(restoreDialog.chosen, window.mergeHistory)
        Label {
            objectName: "restoreConfirmText"
            text: window.mergeHistory ? window.w.restore_merge_confirm : window.w.restore_confirm
            wrapMode: Text.Wrap
            width: 360
        }
    }

    Dialog {
        id: exceptionImportConflictDialog
        objectName: "exceptionImportConflictDialog"
        title: window.w.exception_import_conflict_title
        modal: true
        width: 500
        anchors.centerIn: Overlay.overlay
        property int conflictCount: 0
        onClosed: window.ctrl.cancelExceptionImport()
        ColumnLayout {
            anchors.fill: parent
            spacing: 12
            Label {
                Layout.fillWidth: true
                text: window.w.exception_import_conflict_text.replace(
                    "{count}", exceptionImportConflictDialog.conflictCount)
                wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "exceptionImportOverwrite"
                    text: window.w.exception_import_overwrite
                    primary: true
                    onClicked: {
                        window.ctrl.resolveExceptionImport(true)
                        exceptionImportConflictDialog.close()
                    }
                }
                ActionButton {
                    objectName: "exceptionImportKeep"
                    text: window.w.exception_import_keep
                    onClicked: {
                        window.ctrl.resolveExceptionImport(false)
                        exceptionImportConflictDialog.close()
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: exceptionImportConflictDialog.close()
                }
            }
        }
    }

    Dialog {
        id: manualDialog
        objectName: "manualDialog"
        // Snapshot of the fish/variant chosen in the detail page; the dialog
        // must never silently retarget another fish or variant.
        property string mode: "add"
        property int targetFishId: -1
        property int targetVariant: 0
        title: manualDialog.mode === "delete" ? window.w.manual_remove_title : window.w.manual_title
        modal: true
        width: 400
        anchors.centerIn: Overlay.overlay
        onOpened: {
            manualDayField.value = window.ctrl.tradeDay()
            priceField.text = ""
            if (manualDialog.mode === "add")
                priceField.forceActiveFocus()
        }
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                objectName: "manualDialogHeader"
                text: "#" + manualDialog.targetFishId + "  " + window.marketFishName
                    + " · " + (manualDialog.targetVariant === 0 ? window.w.regular : window.w.shiny)
                font.weight: Font.DemiBold; color: Theme.ink
            }
            Label { text: window.w.manual_day; color: Theme.muted; font.pixelSize: 12 }
            DayField {
                id: manualDayField
                objectName: "manualDayField"
                buttonObjectName: "manualDayButton"
                dialogObjectName: "manualDayDialog"
                Layout.fillWidth: true
                words: window.w
                placeholder: window.w.manual_pick_day || ""
                fieldLabel: window.w.manual_day || ""
                allowClear: false
                forbidSundays: true
                onPicked: day => manualDayField.value = day
            }
            Label {
                visible: manualDialog.mode === "add"
                text: window.w.manual_price; color: Theme.muted; font.pixelSize: 12
            }
            TextField {
                id: priceField; visible: manualDialog.mode === "add"
                Layout.fillWidth: true
                inputMethodHints: Qt.ImhDigitsOnly
                validator: IntValidator { bottom: 1; top: 1000000000 }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton {
                    objectName: "manualSaveButton"
                    visible: manualDialog.mode === "add"
                    enabled: manualDayField.value.length > 0 && priceField.text.length > 0
                    text: window.w.save; primary: true
                    onClicked: {
                        window.ctrl.manual(manualDialog.targetFishId, manualDialog.targetVariant,
                                           manualDayField.value, priceField.text)
                        manualDialog.close()
                    }
                }
                ActionButton {
                    objectName: "manualRemoveButton"
                    visible: manualDialog.mode === "delete"
                    enabled: manualDayField.value.length > 0
                    text: window.w.manual_remove
                    onClicked: {
                        window.ctrl.deleteManualPrice(manualDialog.targetFishId,
                                                      manualDialog.targetVariant, manualDayField.value)
                        manualDialog.close()
                    }
                }
                ActionButton {
                    text: window.w.cancel
                    onClicked: manualDialog.close()
                }
            }
        }
    }
    Dialog {
        id: customDialog
        objectName: "customDialog"
        title: window.w.custom_estimate_title
        modal: true
        width: 620
        anchors.centerIn: Overlay.overlay
        onClosed: {
            if (formulaDialog.visible) formulaDialog.close()
            if (baitFactorsDialog.visible) baitFactorsDialog.close()
            if (locationFactorsDialog.visible) locationFactorsDialog.close()
        }
        ColumnLayout {
            anchors.fill: parent; spacing: 10
            Label {
                Layout.fillWidth: true
                text: window.w.custom_menu_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Label {
                        text: window.w.stats_from
                        color: Theme.muted; font.pixelSize: 12
                    }
                    DayField {
                        id: statsStartField
                        objectName: "statsStartField"
                        buttonObjectName: "statsStartButton"
                        dialogObjectName: "statsStartDialog"
                        defaultButtonObjectName: "statsDefaultDayButton"
                        Layout.fillWidth: true
                        words: window.w
                        defaultDay: window.marketStatsDefaultDay
                        clearResetsToDefault: true
                        value: window.marketStatsStart
                        onPicked: day => window.ctrl.setStatsStart(day)
                        onCleared: window.ctrl.setStatsStart("")
                    }
                }
                CheckBox {
                    objectName: "showDefaultEstimate"
                    text: window.w.stats_show_default
                    checked: window.marketShowDefaultEstimate
                    onToggled: if (window.ctrl) window.ctrl.setShowDefaultEstimate(checked)
                    Layout.alignment: Qt.AlignVCenter
                }
            }
            ActionButton {
                objectName: "customFormulaButton"
                Layout.fillWidth: true
                text: window.w.custom_estimate
                onClicked: formulaDialog.open()
            }
            ActionButton {
                objectName: "customBaitFactors"
                Layout.fillWidth: true
                text: window.w.custom_bait_factors
                onClicked: baitFactorsDialog.open()
            }
            ActionButton {
                objectName: "customLocationFactors"
                Layout.fillWidth: true
                text: window.w.custom_location_factors
                onClicked: locationFactorsDialog.open()
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.custom_close
                    onClicked: customDialog.close()
                }
            }
        }
    }

    Dialog {
        id: exceptionsDialog
        objectName: "exceptionsDialog"
        title: window.w.exception_title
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
                    text: window.w.exception_note
                    color: Theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
                ActionButton {
                    objectName: "exceptionAdd"
                    text: window.w.exception_add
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
                    model: window.marketExceptions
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
                        StateBadge {
                            state: modelData.state
                            words: window.w
                        }
                        ActionButton {
                            text: modelData.builtin ? window.w.exception_reset : window.w.exception_delete
                            visible: modelData.custom
                            onClicked: window.ctrl.deleteEstimateException(modelData.fishId)
                        }
                        ActionButton {
                            text: window.w.exception_edit
                            onClicked: exceptionEditor.openFor(modelData.fishId)
                        }
                    }
                }
            }
            Label {
                Layout.fillWidth: true
                visible: exceptionList.count === 0
                text: window.w.exception_empty
                color: Theme.muted
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.close
                    onClicked: exceptionsDialog.close()
                }
            }
        }
    }

    Dialog {
        id: exceptionEditor
        objectName: "exceptionEditor"
        title: window.w.exception_title
        modal: true
        width: exceptionEditor.fishId < 0 ? 620 : 920
        height: exceptionEditor.fishId < 0 ? 240 : 700
        Behavior on width { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        Behavior on height { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
        anchors.centerIn: Overlay.overlay
        property int fishId: -1
        // Qt boundary: QVariantMap returned by Market.exceptionFor().
        property var info: ({})
        // Qt boundary: QVariantMap of localized strings (Market.words).
        property var words: window.w
        property bool loading: false
        property bool choosing: false
        property string selectedLabel: ""
        property int ratingValue: 0
        property bool ratingInherited: true
        readonly property bool ratingCanReset: info.ratingDefault !== undefined
            && ratingValue !== info.ratingDefault
        readonly property string ratingResetLabel: info.ratingDefault !== undefined
            ? words.exception_default.replace("{value}", fmt(info.ratingDefault) + "\u2605")
            : ""

        function number(field) {
            return Number(field.text.replace(",", "."))
        }
        function fmt(value) {
            if (value === undefined || value === null || value === "")
                return ""
            return Number(value).toString().replace(".", ",")
        }
        function norm(text) {
            return text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "")
        }
        function draft() {
            var d = {}
            d.description = exDescriptionField.text
            if (!ratingInherited) d.rating = ratingValue
            if (!exBaseField.inherited) d.base = exBaseField.number()
            if (!exSizeMinField.inherited && exSizeMinField.text().length) d.size_min = parseInt(exSizeMinField.text())
            if (!exSizeAvgField.inherited && exSizeAvgField.text().length) d.size_avg = parseInt(exSizeAvgField.text())
            if (!exSizeMaxField.inherited && exSizeMaxField.text().length) d.size_max = parseInt(exSizeMaxField.text())
            if (!exFactorField.inherited) d.factor = exFactorField.number()
            if (!exBaitsField.inherited) d.baits = exBaitsField.keys()
            if (!exLocationsField.inherited) d.locations = exLocationsField.keys()
            if (!exLocationFactorField.inherited) d.location_factor = exLocationFactorField.number()
            if (!exRangeLowField.inherited) d.range_low = exRangeLowField.number()
            if (!exRangeField.inherited) d.range_high = exRangeField.number()
            if (!exShinyField.inherited) d.shiny = exShinyField.number()
            if (!exEffectiveFromField.inherited) d.effective_from = exEffectiveFromField.value
            return d
        }
        function changed() {
            if (loading || fishId < 0) return
            var preview = window.ctrl.exceptionPreview(fishId, draft())
            if (!preview.after) {
                exPreviewDefaultRegular.text = ""
                exPreviewDefaultShiny.text = ""
                exPreviewBeforeRegular.text = ""
                exPreviewBeforeShiny.text = ""
                exPreviewAfterRegular.text = ""
                exPreviewAfterShiny.text = ""
                exBadge.state = ""
                return
            }
            exPreviewDefaultRegular.text = words.regular + ": " + preview.default
            exPreviewDefaultShiny.text = words.shiny + ": " + preview.shinyDefault
            exPreviewBeforeRegular.text = words.regular + ": " + preview.before
            exPreviewBeforeShiny.text = words.shiny + ": " + preview.shinyBefore
            exPreviewAfterRegular.text = words.regular + ": " + preview.after
            exPreviewAfterShiny.text = words.shiny + ": " + preview.shinyAfter
            exBadge.state = preview.state
        }
        function setBaseDefault() {
            var defaultBase = fmt(window.marketCustomConfig.base[ratingValue - 1])
            var resetBase = info.baseResetMode === "builtin" ? fmt(info.baseReset) : defaultBase
            exBaseField.setDefault(resetBase, defaultBase)
        }
        function chooseRating(value) {
            ratingValue = value
            ratingInherited = value === info.ratingReset
            setBaseDefault()
            exBaseField.resetToInherited()
            changed()
        }
        function resetRating() {
            ratingValue = info.ratingDefault
            ratingInherited = !(info.ratingResetMode === "builtin"
                                && info.ratingDefault !== info.ratingReset)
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
                exDeleteUser.visible = false
                exBadge.state = ""
                exPreviewDefaultRegular.text = ""
                exPreviewDefaultShiny.text = ""
                exPreviewBeforeRegular.text = ""
                exPreviewBeforeShiny.text = ""
                exPreviewAfterRegular.text = ""
                exPreviewAfterShiny.text = ""
                loading = false
                return
            }
            info = window.ctrl.exceptionFor(id)
            exForm.visible = true
            selectedLabel = info.name + "  #" + id
            exFishField.text = selectedLabel
            ratingInherited = info.ratingMode !== "fixed"
            ratingValue = info.rating
            exBaseField.setState(
                info.baseMode !== "fixed", fmt(info.base), fmt(info.baseReset), fmt(info.baseDefault))
            exSizeMinField.setState(
                info.size_minMode !== "fixed", fmt(info.size_min),
                fmt(info.size_minReset), fmt(info.size_minDefault))
            exSizeAvgField.setState(
                info.size_avgMode !== "fixed", fmt(info.size_avg),
                fmt(info.size_avgReset), fmt(info.size_avgDefault))
            exSizeMaxField.setState(
                info.size_maxMode !== "fixed", fmt(info.size_max),
                fmt(info.size_maxReset), fmt(info.size_maxDefault))
            exFactorField.setState(
                info.factorMode !== "fixed", fmt(info.factor), fmt(info.factorReset), fmt(info.factorDefault))
            exBaitsField.setState(
                info.baitsMode !== "fixed", info.baits, info.baitsReset, info.baitsDefault)
            exLocationsField.options = window.marketLocationOptions
            exLocationsField.setState(
                info.locationsMode !== "fixed", info.locations,
                info.locationsReset, info.locationsDefault)
            exLocationFactorField.setState(
                info.location_factorMode !== "fixed", fmt(info.location_factor),
                fmt(info.location_factorReset), fmt(info.location_factorDefault))
            exRangeLowField.setState(
                info.range_lowMode !== "fixed", fmt(info.range_low),
                fmt(info.range_lowReset), fmt(info.range_lowDefault))
            exRangeField.setState(
                info.range_highMode !== "fixed", fmt(info.range_high),
                fmt(info.range_highReset), fmt(info.range_highDefault))
            exShinyField.setState(
                info.shinyMode !== "fixed", fmt(info.shiny), fmt(info.shinyReset), fmt(info.shinyDefault))
            exEffectiveFromField.setState(
                info.effective_fromMode !== "fixed", info.effective_from || "",
                info.effective_fromReset || "", info.effective_fromDefault || "")
            exDescriptionField.text = info.description
            exBuiltinNote.text = info.builtinDescription
            exBuiltinNote.visible = info.builtinDescription.length > 0
            exDeleteUser.visible = info.hasUser
            exDeleteUser.text = info.builtin ? words.exception_reset : words.exception_delete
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
        onClosed: {
            if (baitPicker.visible) baitPicker.close()
            if (locationPicker.visible) locationPicker.close()
            exEffectiveFromField.closePicker()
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
                    leftPadding: 34
                    rightPadding: 34
                    font.pixelSize: 14
                    color: Theme.ink
                    readOnly: !exceptionEditor.choosing
                    placeholderText: window.w.exception_search
                    placeholderTextColor: Theme.muted
                    selectByMouse: true
                    background: Rectangle {
                        color: Theme.inputBg
                        radius: 7
                        border.color: exFishField.activeFocus ? Theme.accent : Theme.inputBorder
                        border.width: exFishField.activeFocus ? 2 : 1
                    }
                    SearchIcon {
                        objectName: "exceptionSearchIcon"
                        anchors.left: parent.left
                        anchors.leftMargin: 11
                        anchors.verticalCenter: parent.verticalCenter
                        width: 15
                        height: 15
                        iconColor: exFishField.activeFocus ? Theme.accent : Theme.muted
                    }
                    onTextEdited: {
                        if (exceptionEditor.choosing) fishPopup.open()
                    }
                    TapHandler {
                        enabled: !exceptionEditor.choosing && exceptionEditor.fishId >= 0
                        onTapped: exceptionEditor.beginChange()
                    }
                }
                StateBadge {
                    id: exBadge
                    objectName: "exceptionBadge"
                    words: window.w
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
                    model: window.marketExceptionOptions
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
                            StateBadge {
                                state: modelData.state
                                words: window.w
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
                        Layout.fillWidth: false
                        Layout.minimumWidth: 268
                        Layout.maximumWidth: 268
                        Layout.preferredWidth: 268
                        spacing: 4
                        Label { text: window.w.exception_size_min_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exSizeMinField
                            Layout.fillWidth: true
                            objectName: "exceptionSizeMin"
                            words: window.w
                            suffix: " cm"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 281
                        Layout.maximumWidth: 281
                        Layout.preferredWidth: 281
                        spacing: 4
                        Label { text: window.w.exception_size_avg_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exSizeAvgField
                            Layout.fillWidth: true
                            objectName: "exceptionSizeAvg"
                            words: window.w
                            suffix: " cm"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 251
                        Layout.maximumWidth: 251
                        Layout.preferredWidth: 251
                        spacing: 4
                        Label { text: window.w.exception_size_max_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exSizeMaxField
                            Layout.fillWidth: true
                            objectName: "exceptionSizeMax"
                            words: window.w
                            suffix: " cm"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    // Fixed widths keep the asymmetric editor layout stable when values grow.
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 196
                        Layout.maximumWidth: 196
                        Layout.preferredWidth: 196
                        spacing: 4
                        Label { text: window.w.exception_rating; color: Theme.muted; font.pixelSize: 13 }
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
                                enabled: exceptionEditor.ratingCanReset
                                ToolTip.visible: hovered
                                ToolTip.text: exceptionEditor.ratingResetLabel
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
                        Layout.fillWidth: false
                        Layout.minimumWidth: 360
                        Layout.maximumWidth: 360
                        Layout.preferredWidth: 360
                        spacing: 4
                        Label { text: window.w.exception_base_field; color: Theme.muted; font.pixelSize: 13 }
                        EstimateValueField {
                            id: exBaseField
                            Layout.fillWidth: true
                            objectName: "exceptionBase"
                            words: window.w
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 324
                        Layout.maximumWidth: 324
                        Layout.preferredWidth: 324
                        spacing: 4
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: window.w.exception_factor
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        EstimateValueField {
                            id: exFactorField
                            Layout.fillWidth: true
                            objectName: "exceptionFactor"
                            words: window.w
                            suffix: "\u00d7"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }
                Label {
                    id: exBaseLinkNote
                    Layout.fillWidth: true
                    visible: !exBaseField.inherited
                    text: window.w.exception_unlinked
                    color: Theme.blue
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        spacing: 4
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: window.w.exception_location_factor_field
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        EstimateValueField {
                            id: exLocationFactorField
                            Layout.fillWidth: true
                            objectName: "exceptionLocationFactor"
                            words: window.w
                            suffix: "\u00d7"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        spacing: 4
                        Label { text: window.w.exception_locations; color: Theme.muted; font.pixelSize: 13 }
                        BaitPickerField {
                            id: exLocationsField
                            Layout.fillWidth: true
                            objectName: "exceptionLocations"
                            words: window.w
                            fieldLabel: window.w.exception_locations
                            resetText: window.w.exception_locations_reset
                            options: []
                            onChanged: exceptionEditor.changed()
                            onPickerRequested: locationPicker.openFor(exLocationsField.keys())
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 294
                        Layout.maximumWidth: 294
                        Layout.preferredWidth: 294
                        spacing: 4
                        Label { text: window.w.exception_baits; color: Theme.muted; font.pixelSize: 13 }
                        BaitPickerField {
                            id: exBaitsField
                            Layout.fillWidth: true
                            objectName: "exceptionBaits"
                            words: window.w
                            options: window.marketBaitOptions
                            onChanged: exceptionEditor.changed()
                            onPickerRequested: baitPicker.openFor(exBaitsField.keys())
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        spacing: 4
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: window.w.exception_range_low_field
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        EstimateValueField {
                            id: exRangeLowField
                            Layout.fillWidth: true
                            objectName: "exceptionRangeLow"
                            words: window.w
                            suffix: "\u00d7"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        spacing: 4
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: window.w.exception_range_field
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        EstimateValueField {
                            id: exRangeField
                            Layout.fillWidth: true
                            objectName: "exceptionRange"
                            words: window.w
                            suffix: "\u00d7"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        spacing: 4
                        Label {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            elide: Text.ElideRight
                            text: window.w.exception_shiny_field
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        EstimateValueField {
                            id: exShinyField
                            Layout.fillWidth: true
                            objectName: "exceptionShiny"
                            words: window.w
                            suffix: "\u00d7"
                            onChanged: exceptionEditor.changed()
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14
                    ColumnLayout {
                        Layout.fillWidth: false
                        Layout.minimumWidth: 293
                        Layout.maximumWidth: 293
                        Layout.preferredWidth: 293
                        Layout.alignment: Qt.AlignTop
                        spacing: 4
                        Label {
                            text: window.w.exception_effective_from
                            color: Theme.muted
                            font.pixelSize: 13
                        }
                        ExceptionDayField {
                            id: exEffectiveFromField
                            Layout.fillWidth: true
                            objectName: "exceptionEffectiveFrom"
                            words: window.w
                            onChanged: exceptionEditor.changed()
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Label { text: window.w.exception_description; color: Theme.muted; font.pixelSize: 13 }
                        TextArea {
                            id: exDescriptionField
                            Layout.fillWidth: true
                            Layout.preferredHeight: 54
                            placeholderText: window.w.exception_description_hint
                            wrapMode: TextArea.Wrap
                            font.pixelSize: 13
                            onTextChanged: exceptionEditor.changed()
                        }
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
                                text: window.w.exception_preview_none
                                color: Theme.muted
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewDefaultRegular
                                objectName: "exceptionPreviewDefault"
                                color: Theme.ink
                                font.pixelSize: 16
                                font.weight: Font.DemiBold
                            }
                            Label {
                                id: exPreviewDefaultShiny
                                color: Theme.muted
                                font.pixelSize: 13
                            }
                        }
                    }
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
                                text: window.w.exception_preview_before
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
                                text: window.w.exception_preview_after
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
                    text: window.w.exception_delete
                    visible: false
                    onClicked: {
                        window.ctrl.deleteEstimateException(exceptionEditor.fishId)
                        exceptionEditor.close()
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: exceptionEditor.close()
                }
                ActionButton {
                    objectName: "exceptionSave"
                    text: window.w.save
                    primary: true
                    enabled: exceptionEditor.fishId >= 0
                    onClicked: {
                        if (window.ctrl.saveEstimateException(exceptionEditor.fishId, exceptionEditor.draft()))
                            exceptionEditor.close()
                    }
                }
            }
        }
    }

    BaitPickerDialog {
        id: baitPicker
        objectName: "baitPickerDialog"
        words: window.w
        options: window.marketBaitOptions
        defaultKeys: exBaitsField.defaultKeys
        onApplied: keys => exBaitsField.setSelection(keys)
    }

    BaitPickerDialog {
        id: locationPicker
        objectName: "locationPickerDialog"
        words: window.w
        options: exLocationsField.options
        defaultKeys: exLocationsField.defaultKeys
        titleText: window.w.exception_locations_title
        noteText: window.w.exception_locations_note
        resetText: window.w.exception_locations_reset
        optionPrefix: "locationOption"
        dialogPrefix: "locationPicker"
        onApplied: keys => exLocationsField.setSelection(keys)
        onZoneGuideRequested: section => {
            zoneGuideDialog.openGuide(locationPicker.selectedKeys(), true, "exception_picker")
        }
    }

    ZoneGuideDialog {
        id: zoneGuideDialog
        objectName: "zoneGuideDialog"
        words: window.w
        spots: window.ctrl ? window.ctrl.zoneGuideSpots : []
        mapImageUrl: window.ctrl
            ? window.ctrl.mapImageSource("palm_island", window.ctrl.assetRevision) : ""
        onZoneToggled: (key, targetContext) => {
            if (targetContext === "catalog") {
                if (!window.cat)
                    return
                window.cat.toggleLocationFilter(key)
                zoneGuideDialog.highlightedKeys = window.cat.locationFilters
            } else if (targetContext === "exception_picker") {
                locationPicker.toggleItemChecked(key)
                zoneGuideDialog.highlightedKeys = locationPicker.selectedKeys()
            }
        }
    }

    BaitFactorsDialog {
        id: baitFactorsDialog
        objectName: "baitFactorsDialog"
        words: window.w
        options: window.marketBaitOptions
        factors: window.marketCustomConfig["bait_factors"] || ({})
        defaults: window.marketCustomDefaults["bait_factors"] || ({})
        onApplied: values => {
            if (window.ctrl.saveBaitFactors(values))
                baitFactorsDialog.close()
        }
    }

    LocationFactorsDialog {
        id: locationFactorsDialog
        objectName: "locationFactorsDialog"
        words: window.w
        rows: window.marketLocationFactorRows
        defaults: window.marketCustomDefaults["location_factors"] || ({})
        onApplied: values => {
            if (window.ctrl.saveLocationFactors(values))
                locationFactorsDialog.close()
        }
    }

    EstimateFormulaDialog {
        id: formulaDialog
        objectName: "estimateFormulaDialog"
        words: window.w
        values: window.marketCustomConfig
        defaults: window.marketCustomDefaults
        onApplied: values => {
            var base = values["base"] || []
            if (window.ctrl.saveCustomFormula(
                    values["global"], base[0], base[1], base[2], base[3], base[4],
                    values["level_step"], values["range_low"], values["range_high"],
                    values["shiny_factor"]))
                formulaDialog.close()
        }
    }

    Dialog {
        id: syncDialog
        objectName: "syncDialog"
        title: window.w.sync_title
        modal: true
        width: 440
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                Layout.fillWidth: true
                text: window.w.sync_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            CheckBox {
                id: syncNewFish
                objectName: "syncNewFish"
                text: window.w.sync_new_fish
                checked: true
            }
            CheckBox {
                id: syncUpdateFish
                objectName: "syncUpdateFish"
                text: window.w.sync_update_fish
                checked: false
            }
            Label {
                objectName: "syncCooldown"
                Layout.fillWidth: true
                visible: window.marketWikiCooldown > 0
                text: (window.w.sync_wait || "").replace("{seconds}", window.marketWikiCooldown)
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: syncDialog.close()
                }
                ActionButton {
                    objectName: "syncStart"
                    text: window.w.sync_start
                    primary: true
                    enabled: (syncNewFish.checked || syncUpdateFish.checked) && window.marketReady
                             && !window.marketBusy && window.marketWikiCooldown === 0
                    onClicked: {
                        window.ctrl.syncCatalog(syncNewFish.checked, syncUpdateFish.checked)
                        syncDialog.close()
                    }
                }
            }
        }
    }

    Dialog {
        id: trackerDialog
        objectName: "trackerDialog"
        title: window.w.tracker_title
        modal: true
        width: 440
        anchors.centerIn: Overlay.overlay
        ColumnLayout {
            anchors.fill: parent; spacing: 8
            Label {
                Layout.fillWidth: true
                text: window.w.tracker_note
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            CheckBox {
                id: trackerHistory
                objectName: "trackerHistory"
                text: window.w.tracker_history
                checked: true
            }
            CheckBox {
                id: trackerEstimates
                objectName: "trackerEstimates"
                text: window.w.tracker_estimates
                checked: true
            }
            Label {
                objectName: "trackerCooldown"
                Layout.fillWidth: true
                visible: window.marketTrackerCooldown > 0
                text: (window.w.tracker_wait || "").replace("{seconds}", window.marketTrackerCooldown)
                color: Theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap
            }
            RowLayout {
                Layout.fillWidth: true
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: window.w.cancel
                    onClicked: trackerDialog.close()
                }
                ActionButton {
                    objectName: "trackerStart"
                    text: window.w.tracker_start
                    primary: true
                    enabled: (trackerHistory.checked || trackerEstimates.checked) && window.marketReady
                             && !window.marketBusy && window.marketTrackerCooldown === 0
                    onClicked: {
                        window.ctrl.loadTracker(trackerHistory.checked, trackerEstimates.checked)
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
}
