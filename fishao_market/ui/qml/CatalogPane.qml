import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: pane
    objectName: "catalogPane"
    required property var market
    signal customEstimateRequested()
    readonly property var w: market.words
    readonly property bool rangeColumn: width >= 1180
    readonly property bool daysColumn: width >= 1260
    readonly property bool estimateColumn: width >= 820
    readonly property bool customColumn: width >= 920
    readonly property bool todayColumn: width >= 560
    readonly property bool changeColumn: width >= 660
    readonly property bool dateColumn: width >= 1390
    readonly property int rowHeight: 52
    property var savedAnchor: null
    property var returnAnchor: null
    color: Theme.paper; radius: 12; border.color: Theme.line
    Accessible.name: w.catalog

    function anchor() {
        if (!list.count) return null
        const top = Math.max(0, list.contentY - list.originY)
        const index = Math.min(list.count - 1, Math.floor(top / rowHeight))
        return { fish: market.catalog.idAt(index), offset: top - index * rowHeight }
    }
    function restoreAnchor(a) {
        if (!a) return
        const i = market.catalog.indexOf(a.fish)
        if (i < 0) return
        list.forceLayout()
        list.contentY = list.originY + Math.max(0, Math.min(i * rowHeight + a.offset, list.contentHeight - list.height))
    }
    function openFish(id) {
        if (id < 0) return
        if (market.detailId < 0) returnAnchor = anchor()
        market.openFish(id)
    }
    function toneColor(tone) {
        return tone === "up" ? Theme.up : tone === "down" ? Theme.down : Theme.muted
    }
    // Scene coordinates of a row's center, for tests that simulate a real click.
    property int testIndex: -1
    property string testRowCenter: ""
    onTestIndexChanged: {
        const item = list.itemAtIndex(testIndex)
        if (item) {
            const point = item.mapToItem(null, item.width / 2, item.height / 2)
            testRowCenter = point.x + "," + point.y
        } else {
            testRowCenter = "missing count=" + list.count + " w=" + list.width + " h=" + list.height
                    + " contentH=" + list.contentHeight
        }
    }
    function focusSearch() {
        search.forceActiveFocus()
        search.selectAll()
    }
    function moveSelection(delta) {
        const current = market.catalog.indexOf(market.selectedId)
        const next = Math.max(0, Math.min(list.count - 1, current + delta))
        if (next < list.count) {
            market.selectFish(market.catalog.idAt(next))
            list.positionViewAtIndex(next, ListView.Contain)
        }
    }
    Connections {
        target: pane.market.catalog
        function onReordering() { pane.savedAnchor = pane.anchor() }
        function onReordered() { pane.restoreAnchor(pane.savedAnchor); pane.savedAnchor = null }
    }

    component Heading: AbstractButton {
        required property string field
        implicitHeight: 32
        font.pixelSize: 12
        font.weight: Font.DemiBold
        contentItem: Text {
            text: parent.text + (pane.market.catalog.sortKey === parent.field
                                ? (pane.market.catalog.descending ? " ↓" : " ↑") : "")
            color: parent.visualFocus || pane.market.catalog.sortKey === parent.field ? Theme.teal : Theme.muted
            font: parent.font
            horizontalAlignment: parent.field === "name" || parent.field === "rarity" ? Text.AlignLeft : Text.AlignRight
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        onClicked: {
            pane.market.catalog.sortBy(field)
            list.positionViewAtBeginning()
        }
    }
    component Value: Text {
        color: Theme.ink
        font.pixelSize: 14
        horizontalAlignment: Text.AlignRight
        elide: Text.ElideRight
    }

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 1; spacing: 0
        ColumnLayout {
            Layout.fillWidth: true
            Layout.margins: 16; spacing: 10
            ColumnLayout {
                id: titleBlock
                objectName: "titleBlock"
                Layout.fillWidth: true
                spacing: 1
                Label { text: pane.w.eyebrow; color: Theme.teal; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.25 }
                Label { text: pane.w.catalog; color: Theme.ink; font.pixelSize: 24; font.weight: Font.DemiBold }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                VariantSwitch {
                    objectName: "variantSwitch"
                    Layout.alignment: Qt.AlignVCenter
                    Layout.preferredWidth: 168
                    Layout.fillWidth: false
                    words: pane.w; variant: pane.market.variant
                    onChosen: value => pane.market.setVariant(value)
                }
                TextField {
                    id: search; objectName: "catalogSearch"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 140
                    Layout.maximumWidth: 200
                    Layout.alignment: Qt.AlignVCenter
                    implicitHeight: 38
                    leftPadding: 12; rightPadding: 34
                    font.pixelSize: 14; color: Theme.ink
                    placeholderText: pane.w.search_hint
                    placeholderTextColor: Theme.muted
                    Accessible.name: pane.w.search
                    selectByMouse: true
                    background: Rectangle {
                        color: "#f7faf9"; radius: 7
                        border.color: search.activeFocus ? Theme.teal : Theme.line
                        border.width: search.activeFocus ? 2 : 1
                    }
                    onTextChanged: {
                        pane.market.catalog.filter(text)
                        list.positionViewAtBeginning()
                    }
                    onAccepted: {
                        const idx = pane.market.catalog.indexOf(pane.market.selectedId)
                        pane.openFish(pane.market.catalog.idAt(idx < 0 ? 0 : idx))
                    }
                    Keys.onDownPressed: { list.forceActiveFocus(); pane.moveSelection(1) }
                    Keys.onEscapePressed: event => {
                        if (pane.market.detailId >= 0) pane.market.closeDetail()
                        else search.clear()
                        event.accepted = true
                    }
                    ToolButton {
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        visible: search.text.length > 0
                        text: "×"; Accessible.name: pane.w.clear
                        onClicked: { search.clear(); search.forceActiveFocus() }
                    }
                }
                Item { Layout.preferredWidth: 8 }
                RowLayout {
                    id: actions
                    objectName: "catalogActions"
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 8
                    ActionButton {
                        objectName: "wikiAction"
                        text: pane.market.wikiCooldown > 0
                              ? pane.w.wiki_wait.replace("{seconds}", pane.market.wikiCooldown)
                              : pane.w.wiki
                        hint: pane.market.wikiCooldown > 0
                              ? pane.w.cooldown_hint.replace("{seconds}", pane.market.wikiCooldown)
                              : ""
                        primary: true
                        font.pixelSize: 13
                        Layout.preferredWidth: 178
                        Layout.minimumWidth: 140
                        Layout.fillWidth: false
                        enabled: pane.market.ready && !pane.market.busy && pane.market.wikiCooldown === 0
                        onClicked: pane.market.updateFrom("wiki")
                    }
                    ActionButton {
                        objectName: "trackerAction"
                        text: pane.market.trackerCooldown > 0
                              ? pane.w.tracker_wait.replace("{seconds}", pane.market.trackerCooldown)
                              : pane.w.tracker
                        hint: pane.market.trackerCooldown > 0
                              ? pane.w.cooldown_hint.replace("{seconds}", pane.market.trackerCooldown)
                              : ""
                        font.pixelSize: 13
                        Layout.preferredWidth: 168
                        Layout.minimumWidth: 130
                        Layout.fillWidth: false
                        enabled: pane.market.ready && !pane.market.busy && pane.market.trackerCooldown === 0
                        onClicked: pane.market.updateFrom("tracker")
                    }
                    ActionButton {
                        objectName: "customAction"
                        text: pane.w.custom_estimate + (pane.market.customModified ? " •" : "")
                        font.pixelSize: 13
                        Layout.preferredWidth: 130
                        Layout.minimumWidth: 100
                        Layout.fillWidth: false
                        enabled: pane.market.ready && !pane.market.busy
                        onClicked: pane.customEstimateRequested()
                    }
                }
                Item {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Layout.maximumWidth: 220
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true; implicitHeight: 34; color: "#f2f7f5"
            RowLayout {
                anchors.fill: parent; anchors.leftMargin: 16; anchors.rightMargin: 22; spacing: 10
                Heading { field: "name"; text: pane.w.name; Layout.fillWidth: true }
                Heading {
                    objectName: "rarityHeading"
                    field: "rarity"; text: pane.w.rarity
                    Layout.preferredWidth: 78
                }
                Heading {
                    objectName: "todayHeading"
                    field: "today"; text: pane.w.today
                    visible: pane.todayColumn; Layout.preferredWidth: 100
                }
                Heading {
                    objectName: "saleHeading"
                    field: "sale"; text: pane.w.sale_heading
                    Layout.preferredWidth: 120
                }
                Heading {
                    objectName: "changeHeading"
                    field: "change"; text: pane.w.change_typical
                    visible: pane.changeColumn; Layout.preferredWidth: 110
                }
                Heading { field: "typical"; text: pane.w.typical; Layout.preferredWidth: 100 }
                Heading { field: "observed"; text: pane.w.observed; visible: pane.rangeColumn; Layout.preferredWidth: 119 }
                Heading { field: "estimate"; text: pane.w.estimate; visible: pane.estimateColumn; Layout.preferredWidth: 113 }
                Heading {
                    field: "custom"
                    text: pane.w.custom_estimate + (pane.market.customModified ? " •" : "")
                    visible: pane.customColumn
                    Layout.preferredWidth: 113
                }
                Heading { field: "days"; text: pane.w.days_short; visible: pane.daysColumn; Layout.preferredWidth: 100 }
                Heading { field: "latest"; text: pane.w.latest; visible: pane.dateColumn; Layout.preferredWidth: 112 }
            }
        }
        Item {
            Layout.fillWidth: true; Layout.fillHeight: true
            ListView {
                id: list; objectName: "catalogList"
                anchors.fill: parent; clip: true
                model: pane.market.catalog
                reuseItems: true; currentIndex: -1
                boundsBehavior: Flickable.StopAtBounds
                keyNavigationEnabled: false; activeFocusOnTab: true
                Keys.onDownPressed: pane.moveSelection(1)
                Keys.onUpPressed: pane.moveSelection(-1)
                Keys.onReturnPressed: pane.openFish(pane.market.selectedId)
                Keys.onEnterPressed: pane.openFish(pane.market.selectedId)
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                delegate: ItemDelegate {
                    id: row
                    objectName: "fishRow"
                    required property int fishId
                    required property string fishName
                    required property string otherName
                    required property int rarity
                    required property string typicalText
                    required property string observedText
                    required property string estimateText
                    required property string customText
                    required property string todayText
                    required property string saleText
                    required property string saleHint
                    required property string saleTone
                    required property string changeText
                    required property string todayTone
                    required property string changeTone
                    required property int days
                    required property string latest
                    readonly property bool picked: pane.market.selectedId === fishId
                    width: ListView.view.width; height: pane.rowHeight
                    leftPadding: 16; rightPadding: 22; topPadding: 0; bottomPadding: 0
                    hoverEnabled: true
                    focusPolicy: Qt.NoFocus
                    Accessible.name: fishName + ", " + pane.w.rarity + " " + rarity + " / 5, " + pane.w.today + " " + todayText + ", " + pane.w.sale_heading + " " + saleText + ", " + pane.w.change_typical + " " + changeText
                    // One click opens the fish detail; openFish selects the row too.
                    onClicked: pane.openFish(fishId)
                    background: Rectangle {
                        color: row.picked ? Theme.mint : (row.hovered ? "#f1f7f5" : Theme.paper)
                        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: "#edf2f0" }
                        Rectangle { visible: row.picked; height: parent.height; width: 3; color: Theme.teal }
                    }
                    contentItem: RowLayout {
                        spacing: 10
                        ColumnLayout {
                            Layout.fillWidth: true; Layout.minimumWidth: 0; spacing: 1
                            Text {
                                Layout.fillWidth: true; text: row.fishName; font.pixelSize: 15
                                font.weight: Font.DemiBold; color: Theme.ink; elide: Text.ElideRight
                            }
                            Text {
                                Layout.fillWidth: true; text: "#" + row.fishId + (row.otherName !== row.fishName ? "  ·  " + row.otherName : "")
                                color: Theme.muted; font.pixelSize: 11; elide: Text.ElideRight
                            }
                        }
                        RarityStars {
                            rating: row.rarity
                            visible: row.rarity > 0
                            Layout.preferredWidth: 78
                            Layout.alignment: Qt.AlignVCenter
                        }
                        Value {
                            text: "—"; visible: row.rarity === 0
                            Layout.preferredWidth: 78; color: Theme.muted
                        }
                        Value {
                            text: row.todayText; visible: pane.todayColumn
                            Layout.preferredWidth: 100; font.weight: Font.DemiBold
                            color: pane.toneColor(row.todayTone)
                        }
                        Value {
                            text: row.saleText; Layout.preferredWidth: 120
                            font.weight: Font.DemiBold
                            color: row.saleTone === "up" ? Theme.up : Theme.ink
                            HoverHandler { id: saleHover }
                            ToolTip.visible: saleHover.hovered
                            ToolTip.delay: 300
                            ToolTip.text: row.saleHint
                        }
                        Value {
                            text: row.changeText; visible: pane.changeColumn
                            Layout.preferredWidth: 110; font.weight: Font.DemiBold
                            color: pane.toneColor(row.changeTone)
                        }
                        Value { text: row.typicalText; font.weight: Font.DemiBold; Layout.preferredWidth: 100 }
                        Value { text: row.observedText; visible: pane.rangeColumn; Layout.preferredWidth: 119 }
                        Value { text: row.estimateText; visible: pane.estimateColumn; Layout.preferredWidth: 113; color: Theme.violet }
                        Value { text: row.customText; visible: pane.customColumn; Layout.preferredWidth: 113; color: Theme.blue }
                        Value { text: row.days; visible: pane.daysColumn; Layout.preferredWidth: 100 }
                        Value { text: row.latest; visible: pane.dateColumn; Layout.preferredWidth: 112 }
                    }
                }
            }
            Label {
                anchors.centerIn: parent
                visible: list.count === 0
                text: pane.market.ready ? pane.w.no_results : pane.w.startup
                color: Theme.muted
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
        Label {
            Layout.fillWidth: true; Layout.margins: 12
            text: pane.w.results.replace("{shown}", pane.market.catalog.count).replace("{total}", pane.market.catalog.total)
            color: Theme.muted; font.pixelSize: 13
            elide: Text.ElideRight
        }
    }
    function focusList() { list.forceActiveFocus() }
}
