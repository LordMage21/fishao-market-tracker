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
                text: market.words.wiki
                primary: true
                enabled: market.ready && !market.busy
                onClicked: market.updateFrom("wiki")
            }
            ActionButton {
                text: market.words.tracker
                onDark: true
                enabled: market.ready && !market.busy
                onClicked: market.updateFrom("tracker")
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
                MenuItem { text: market.words.bundle; onTriggered: market.updateFrom("bundle") }
                MenuSeparator {}
                MenuItem {
                    text: market.words.manual_button
                    enabled: market.selectedId >= 0
                    onTriggered: manualDialog.open()
                }
            }
            ComboBox {
                id: languageBox
                model: ["Čeština", "English"]
                currentIndex: market.language === "en" ? 1 : 0
                implicitWidth: 118
                onActivated: index => market.setLanguage(index === 1 ? "en" : "cs")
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
}
