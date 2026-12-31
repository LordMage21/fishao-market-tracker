pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Item {
    id: root
    // Qt boundary: QVariantList of {key, label} maps supplied by Market.
    property var options: []
    // Qt boundary: QVariantList of selected key strings supplied by Catalog.
    property var selectedKeys: []
    property string allLabel: "All"
    property string clearLabel: "Clear"
    property string selectedCountTemplate: "Selected: {count}"
    property string accessibleLabel: ""
    property string optionPrefix: "filterOption"
    property string controlPrefix: "filterDropdown"
    property int columns: 3
    property int popupWidth: 580
    property bool controlEnabled: true
    readonly property bool popupOpen: dropdownPopup.visible
    readonly property bool hasSelection: selectedKeys && selectedKeys.length > 0
    readonly property string displayText: summaryText()
    readonly property string tooltipText: fullSelectionText()

    signal toggled(string key)
    signal cleared()

    implicitWidth: 210
    implicitHeight: 34

    function closePopup() {
        if (dropdownPopup.visible)
            dropdownPopup.close()
    }

    function openPopup() {
        if (root.controlEnabled && !dropdownPopup.visible)
            dropdownPopup.open()
    }

    function togglePopup() {
        if (!root.controlEnabled)
            return
        if (dropdownPopup.visible)
            dropdownPopup.close()
        else
            dropdownPopup.open()
    }

    function labelFor(key) {
        if (options) {
            for (var i = 0; i < options.length; i++) {
                if (String(options[i].key) === String(key))
                    return String(options[i].label)
            }
        }
        return String(key)
    }

    function isSelected(key) {
        if (!selectedKeys)
            return false
        var needle = String(key)
        for (var i = 0; i < selectedKeys.length; i++) {
            if (String(selectedKeys[i]) === needle)
                return true
        }
        return false
    }

    function summaryText() {
        if (!selectedKeys || selectedKeys.length === 0)
            return allLabel
        var first = labelFor(selectedKeys[0])
        if (selectedKeys.length === 1)
            return first
        return first + " +" + String(selectedKeys.length - 1)
    }

    function fullSelectionText() {
        if (!selectedKeys || selectedKeys.length === 0)
            return ""
        var names = []
        for (var i = 0; i < selectedKeys.length; i++)
            names.push(labelFor(selectedKeys[i]))
        return names.join(", ")
    }

    Rectangle {
        id: triggerFrame
        anchors.fill: parent
        radius: 7
        color: dropdownPopup.visible ? Theme.surface
             : (root.hasSelection ? Theme.mint
                : (triggerHover.hovered && root.controlEnabled ? Theme.buttonHover : Theme.inputBg))
        border.width: (dropdownPopup.visible || triggerBtn.visualFocus) ? 2 : 1
        border.color: (dropdownPopup.visible || triggerBtn.visualFocus || root.hasSelection)
                      ? Theme.accent
                      : (triggerHover.hovered && root.controlEnabled ? Theme.accent : Theme.inputBorder)
        opacity: root.controlEnabled ? 1.0 : 0.55

        HoverHandler { id: triggerHover }
        ToolTip.visible: triggerHover.hovered && root.tooltipText.length > 0 && !dropdownPopup.visible
        ToolTip.delay: 350
        ToolTip.text: root.tooltipText

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 10
            anchors.rightMargin: 6
            spacing: 4

            AbstractButton {
                id: triggerBtn
                objectName: root.controlPrefix + "Button"
                Layout.fillWidth: true
                Layout.fillHeight: true
                enabled: root.controlEnabled
                focusPolicy: Qt.StrongFocus
                Accessible.role: Accessible.ComboBox
                Accessible.name: (root.accessibleLabel || root.allLabel) + ": " + root.displayText
                onClicked: root.togglePopup()
                contentItem: Label {
                    objectName: root.controlPrefix + "Label"
                    text: root.displayText
                    color: root.hasSelection ? Theme.ink : Theme.muted
                    font.pixelSize: 13
                    font.weight: root.hasSelection ? Font.DemiBold : Font.Normal
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                }
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.NoButton
                    cursorShape: root.controlEnabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                }
            }

            AbstractButton {
                id: clearBtn
                objectName: root.controlPrefix + "Clear"
                visible: root.hasSelection
                enabled: root.controlEnabled
                implicitWidth: 20
                implicitHeight: 20
                focusPolicy: Qt.NoFocus
                Accessible.name: root.clearLabel
                onClicked: root.cleared()
                background: Rectangle {
                    radius: 10
                    color: clearHover.hovered ? Theme.rowHover : "transparent"
                    HoverHandler { id: clearHover }
                }
                contentItem: Text {
                    text: "×"
                    color: Theme.muted
                    font.pixelSize: 14
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                MouseArea {
                    anchors.fill: parent
                    acceptedButtons: Qt.NoButton
                    cursorShape: Qt.PointingHandCursor
                }
            }

            Text {
                text: dropdownPopup.visible ? "▴" : "▾"
                color: dropdownPopup.visible || root.hasSelection ? Theme.accent : Theme.muted
                font.pixelSize: 11
                Layout.rightMargin: 2
            }
        }
    }

    // Anchored inline-feeling popup: fixed under the trigger (never follows cursor),
    // non-modal with no dim backdrop, stays open on mouse exit until clicking outside,
    // clicking the trigger again, or pressing Escape.
    Popup {
        id: dropdownPopup
        objectName: root.controlPrefix + "Popup"
        parent: root
        x: 0
        y: root.height + 4
        width: Math.min(
            root.popupWidth,
            root.Window.window ? Math.max(280, root.Window.window.width - 40) : root.popupWidth
        )
        height: Math.min(
            420,
            root.Window.window ? Math.max(200, root.Window.window.height - 160) : 420,
            popupColumn.implicitHeight + 20
        )
        modal: false
        dim: false
        focus: true
        padding: 10
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent

        background: Rectangle {
            color: Theme.paper
            border.color: Theme.line
            border.width: 1
            radius: 8
        }

        contentItem: ColumnLayout {
            id: popupColumn
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                AbstractButton {
                    id: allOptionBtn
                    objectName: root.controlPrefix + "AllOption"
                    Layout.fillWidth: true
                    implicitHeight: 30
                    hoverEnabled: true
                    onClicked: root.cleared()
                    background: Rectangle {
                        radius: 6
                        color: !root.hasSelection ? Theme.mint
                             : (allOptionBtn.hovered ? Theme.rowHover : "transparent")
                    }
                    contentItem: RowLayout {
                        spacing: 6
                        Item {
                            Layout.preferredWidth: 16
                            Layout.preferredHeight: 16
                            Text {
                                anchors.centerIn: parent
                                visible: !root.hasSelection
                                text: "✓"
                                color: Theme.accent
                                font.pixelSize: 13
                                font.bold: true
                            }
                        }
                        Label {
                            Layout.fillWidth: true
                            text: root.allLabel
                            color: Theme.ink
                            font.pixelSize: 13
                            font.weight: !root.hasSelection ? Font.DemiBold : Font.Normal
                            elide: Text.ElideRight
                        }
                    }
                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.NoButton
                        cursorShape: Qt.PointingHandCursor
                    }
                }

                Label {
                    visible: root.hasSelection
                    text: root.selectedCountTemplate.replace(
                        "{count}", String(root.selectedKeys ? root.selectedKeys.length : 0)
                    )
                    color: Theme.muted
                    font.pixelSize: 12
                    Layout.rightMargin: 4
                }
            }

            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.line
            }

            Flickable {
                id: gridFlick
                Layout.fillWidth: true
                Layout.fillHeight: true
                implicitHeight: optionsGrid.implicitHeight
                clip: true
                contentHeight: optionsGrid.implicitHeight
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                GridLayout {
                    id: optionsGrid
                    width: gridFlick.width
                    columns: root.columns
                    columnSpacing: 6
                    rowSpacing: 2

                    Repeater {
                        id: optionRepeater
                        objectName: root.controlPrefix + "Repeater"
                        model: root.options
                        delegate: AbstractButton {
                            id: optionBtn
                            // Qt boundary: delegate modelData - {key, label} map from Market options.
                            required property var modelData
                            readonly property bool chosen: root.isSelected(modelData.key)
                            objectName: root.optionPrefix + "_" + String(modelData.key)
                            Layout.fillWidth: true
                            implicitHeight: 30
                            hoverEnabled: true
                            Accessible.role: Accessible.CheckBox
                            Accessible.checked: chosen
                            Accessible.name: String(modelData.label)
                            onClicked: root.toggled(String(modelData.key))

                            background: Rectangle {
                                radius: 6
                                color: optionBtn.chosen ? Theme.mint
                                     : (optionBtn.hovered ? Theme.rowHover : "transparent")
                            }

                            contentItem: RowLayout {
                                spacing: 6
                                Item {
                                    Layout.preferredWidth: 16
                                    Layout.preferredHeight: 16
                                    Text {
                                        anchors.centerIn: parent
                                        visible: optionBtn.chosen
                                        text: "✓"
                                        color: Theme.accent
                                        font.pixelSize: 13
                                        font.bold: true
                                    }
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: String(optionBtn.modelData.label)
                                    color: Theme.ink
                                    font.pixelSize: 13
                                    font.weight: optionBtn.chosen ? Font.DemiBold : Font.Normal
                                    elide: Text.ElideRight
                                }
                            }

                            MouseArea {
                                anchors.fill: parent
                                acceptedButtons: Qt.NoButton
                                cursorShape: Qt.PointingHandCursor
                            }
                        }
                    }
                }
            }
        }
    }
}
