pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Modular Palm Island (A-H) zone map modal usable from catalog filter,
// exception location picker (both interactive toggle) and fish detail
// (read-only highlight).  Works offline using a crisp 13x13 schematic grid and
// seamlessly overlays the same interactive zone grid on top of a user-supplied
// Palm Island image from the external asset pack when present.
Dialog {
    id: root
    objectName: "zoneGuideDialog"
    title: words.zone_guide_palm_title || "Palm Island — zóny A–H"
    modal: true
    width: Math.min(720, parent ? Math.max(380, parent.width - 32) : 720)
    height: Math.min(640, parent ? Math.max(380, parent.height - 32) : 640)
    anchors.centerIn: Overlay.overlay
    padding: 18

    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // Qt boundary: QVariantList of zone spot maps from Market.zoneGuideSpots.
    property var spots: []
    property list<string> highlightedKeys: []
    property string mapImageUrl: ""
    property bool interactiveToggle: false
    // Identifies who opened the modal ("catalog", "exception_picker", "detail").
    property string targetContext: ""
    property string hoveredCode: ""
    property bool showPackImage: true

    signal zoneToggled(string key, string targetContext)

    readonly property list<string> palmGrid: [
        "BBBAAAAAACCCC",
        "BBAAAAAADDDAC",
        "BAAAAA..DDAAA",
        "AAA.......AAA",
        "AA...EE...AAA",
        "AA..EEEEEFFAA",
        "AA..EEEEEFFAA",
        "AA...EE....AA",
        "AA........AAA",
        "AAA...AH.AAAA",
        "GAAAAAAAAAAAG",
        "GGAAAAAAAAAGG",
        "GGGAAAAAAAGGG"
    ]
    readonly property int gridSize: 13
    // Official Palm Island zone map uses a 12.5x12.5 viewBox over the 13x13
    // cell grid so the rightmost column (col=12) and bottom row (row=12) are
    // half-width/half-height edge cells aligned to the 1000x1000 island image.
    readonly property real gridViewSize: 12.5
    readonly property bool hasPackImage: mapImageUrl.length > 0
    readonly property bool showingPackImage: hasPackImage && showPackImage
    readonly property bool anyPalmHighlighted: hasHighlightedPalmSpot()
    // Qt boundary: QVariantList of Palm Island spot maps sorted by zone code.
    readonly property var palmSpots: buildPalmSpots()

    function spotKey(spot) {
        if (!spot)
            return ""
        if (spot.key !== undefined && spot.key !== null)
            return String(spot.key)
        if (spot.id !== undefined && spot.id !== null)
            return String(spot.id)
        return ""
    }

    function spotMapGroup(spot) {
        if (!spot)
            return ""
        if (spot.mapGroup !== undefined && spot.mapGroup !== null)
            return String(spot.mapGroup)
        if (spot.map_group !== undefined && spot.map_group !== null)
            return String(spot.map_group)
        return ""
    }

    function buildPalmSpots() {
        const result = []
        if (!spots || !spots.length)
            return result
        for (let i = 0; i < spots.length; i++) {
            const spot = spots[i]
            if (spotMapGroup(spot) === "palm_island")
                result.push(spot)
        }
        result.sort(function(a, b) {
            return String(a.code || "").localeCompare(String(b.code || ""))
        })
        return result
    }

    function isKeyHighlighted(key) {
        const needle = String(key || "")
        if (!needle.length || !highlightedKeys)
            return false
        for (let i = 0; i < highlightedKeys.length; i++) {
            if (String(highlightedKeys[i]) === needle)
                return true
        }
        return false
    }

    function spotKeyForCode(code) {
        const target = String(code || "").toUpperCase()
        for (let i = 0; i < palmSpots.length; i++) {
            if (String(palmSpots[i].code || "").toUpperCase() === target)
                return spotKey(palmSpots[i])
        }
        return ""
    }

    function isCodeHighlighted(code) {
        const key = spotKeyForCode(code)
        return key.length > 0 && isKeyHighlighted(key)
    }

    function hasHighlightedPalmSpot() {
        for (let i = 0; i < palmSpots.length; i++) {
            if (isKeyHighlighted(spotKey(palmSpots[i])))
                return true
        }
        return false
    }

    function gridCodeAt(col, row) {
        if (row < 0 || row >= palmGrid.length)
            return ""
        const line = palmGrid[row]
        if (col < 0 || col >= line.length)
            return ""
        return line.charAt(col)
    }

    function zoneFillColor(code, highlighted, hovered, dimmed, overlayOnImage) {
        const dark = Theme.isDark
        let hex = dark ? "#2A3945" : "#ECE4CE"
        if (code === "A") hex = dark ? "#2E5B7D" : "#6FB6DC"
        else if (code === "B") hex = dark ? "#2D6B63" : "#6EC2AF"
        else if (code === "C") hex = dark ? "#4A5289" : "#8FA0DA"
        else if (code === "D") hex = dark ? "#764B80" : "#BC92CC"
        else if (code === "E") hex = dark ? "#236888" : "#56AEC9"
        else if (code === "F") hex = dark ? "#467551" : "#8AC78E"
        else if (code === "G") hex = dark ? "#8A663B" : "#DBB072"
        else if (code === "H") hex = dark ? "#8F4B56" : "#DF929A"
        else if (code === ".") return overlayOnImage ? "transparent" : (dark ? "#2E352B" : "#E8DFC5")

        if (overlayOnImage) {
            let alpha = 0.24
            if (hovered) alpha = 0.56
            else if (highlighted) alpha = 0.46
            else if (dimmed) alpha = 0.10
            return Qt.rgba(Qt.color(hex).r, Qt.color(hex).g, Qt.color(hex).b, alpha)
        }
        const c = Qt.color(hex)
        if (hovered)
            return dark ? Qt.lighter(c, 1.32) : Qt.darker(c, 1.10)
        if (highlighted)
            return dark ? Qt.lighter(c, 1.18) : Qt.darker(c, 1.05)
        if (dimmed) {
            const bg = Qt.color(Theme.surface)
            return Qt.rgba(c.r * 0.35 + bg.r * 0.65, c.g * 0.35 + bg.g * 0.65, c.b * 0.35 + bg.b * 0.65, 1.0)
        }
        return c
    }

    function openGuide(highlightKeys, toggleAllowed, context) {
        highlightedKeys = highlightKeys ? highlightKeys : []
        interactiveToggle = !!toggleAllowed
        targetContext = context || ""
        hoveredCode = ""
        showPackImage = mapImageUrl.length > 0
        open()
        schematicCanvas.requestPaint()
    }

    onHighlightedKeysChanged: schematicCanvas.requestPaint()
    onHoveredCodeChanged: schematicCanvas.requestPaint()
    onShowPackImageChanged: schematicCanvas.requestPaint()
    onMapImageUrlChanged: schematicCanvas.requestPaint()
    onVisibleChanged: {
        if (visible)
            schematicCanvas.requestPaint()
    }

    Connections {
        target: Theme
        function onModeChanged() { schematicCanvas.requestPaint() }
    }

    background: Rectangle {
        color: Theme.paper
        border.color: Theme.line
        border.width: 1
        radius: 10
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Label {
                Layout.fillWidth: true
                text: root.interactiveToggle
                      ? (root.words.zone_guide_click_hint || "Kliknutím na zónu na mapě ji přepneš.")
                      : (root.anyPalmHighlighted
                         ? (root.words.zone_guide_fish_note || "Zvýrazněné zóny označují výskyt vybrané ryby.")
                         : "")
                visible: text.length > 0
                color: Theme.muted
                font.pixelSize: 12
                wrapMode: Text.Wrap
            }

            Rectangle {
                visible: root.hasPackImage
                implicitWidth: modeRow.implicitWidth + 4
                implicitHeight: 28
                radius: 6
                color: Theme.surface
                border.color: Theme.line
                border.width: 1

                RowLayout {
                    id: modeRow
                    anchors.centerIn: parent
                    spacing: 2

                    AbstractButton {
                        objectName: "zoneGuidePackModeButton"
                        implicitHeight: 24
                        leftPadding: 8; rightPadding: 8
                        hoverEnabled: true
                        onClicked: root.showPackImage = true
                        background: Rectangle {
                            radius: 5
                            color: root.showingPackImage ? Theme.teal
                                 : (parent.hovered ? Theme.rowHover : "transparent")
                        }
                        contentItem: Label {
                            text: root.words.zone_guide_mode_pack || "Obrázek z packu"
                            color: root.showingPackImage ? Theme.primaryText : Theme.ink
                            font.pixelSize: 11
                            font.weight: root.showingPackImage ? Font.DemiBold : Font.Normal
                            verticalAlignment: Text.AlignVCenter
                        }
                    }

                    AbstractButton {
                        objectName: "zoneGuideSchematicModeButton"
                        implicitHeight: 24
                        leftPadding: 8; rightPadding: 8
                        hoverEnabled: true
                        onClicked: root.showPackImage = false
                        background: Rectangle {
                            radius: 5
                            color: !root.showingPackImage ? Theme.teal
                                 : (parent.hovered ? Theme.rowHover : "transparent")
                        }
                        contentItem: Label {
                            text: root.words.zone_guide_mode_schematic || "Schematická mapa"
                            color: !root.showingPackImage ? Theme.primaryText : Theme.ink
                            font.pixelSize: 11
                            font.weight: !root.showingPackImage ? Font.DemiBold : Font.Normal
                            verticalAlignment: Text.AlignVCenter
                        }
                    }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 240
            radius: 7
            color: Theme.surface
            border.color: Theme.line
            border.width: 1

            Item {
                id: mapSquare
                readonly property real side: Math.max(160, Math.min(parent.width - 16, parent.height - 16))
                width: side
                height: side
                anchors.centerIn: parent

                Image {
                    id: packMapImage
                    objectName: "palmIslandPackImage"
                    anchors.fill: parent
                    visible: root.showingPackImage
                    source: root.showingPackImage ? root.mapImageUrl : ""
                    fillMode: Image.PreserveAspectFit
                    smooth: true
                    asynchronous: true
                }

                Canvas {
                    id: schematicCanvas
                    objectName: "palmIslandSchematicCanvas"
                    anchors.fill: parent
                    clip: true
                    onWidthChanged: requestPaint()
                    onHeightChanged: requestPaint()
                    Component.onCompleted: requestPaint()

                    onPaint: {
                        const ctx = getContext("2d")
                        ctx.clearRect(0, 0, width, height)
                        const n = root.gridSize
                        const viewN = root.gridViewSize
                        const cellW = width / viewN
                        const cellH = height / viewN
                        const anyHi = root.anyPalmHighlighted
                        const onImage = root.showingPackImage

                        // Pass 1: flat zone tiles (semi-transparent over pack image, opaque in schematic mode).
                        for (let row = 0; row < n; row++) {
                            const y0 = row * cellH
                            const y1 = Math.min(height, (row + 1) * cellH)
                            for (let col = 0; col < n; col++) {
                                const code = root.gridCodeAt(col, row)
                                const isZone = code !== "."
                                const hi = isZone && root.isCodeHighlighted(code)
                                const hov = isZone && root.hoveredCode === code
                                const dim = isZone && anyHi && !hi && !hov
                                const fill = root.zoneFillColor(code, hi, hov, dim, onImage)
                                if (fill !== "transparent") {
                                    const x0 = col * cellW
                                    const x1 = Math.min(width, (col + 1) * cellW)
                                    ctx.fillStyle = fill
                                    ctx.fillRect(x0, y0, Math.ceil(x1 - x0), Math.ceil(y1 - y0))
                                }
                            }
                        }

                        // Pass 2: subtle grid lines aligned to the 12.5x12.5 viewBox.
                        const gridColor = Qt.color(onImage ? "#FFFFFF" : Theme.line)
                        ctx.strokeStyle = Qt.rgba(gridColor.r, gridColor.g, gridColor.b, onImage ? 0.25 : 0.65)
                        ctx.lineWidth = 1
                        for (let i = 0; i < n; i++) {
                            const gx = Math.round(i * cellW) + 0.5
                            const gy = Math.round(i * cellH) + 0.5
                            if (gx < width) {
                                ctx.beginPath()
                                ctx.moveTo(gx, 0)
                                ctx.lineTo(gx, height)
                                ctx.stroke()
                            }
                            if (gy < height) {
                                ctx.beginPath()
                                ctx.moveTo(0, gy)
                                ctx.lineTo(width, gy)
                                ctx.stroke()
                            }
                        }
                        ctx.strokeRect(0.5, 0.5, width - 1, height - 1)

                        // Pass 3: crisp outer contour around highlighted or hovered zones.
                        function drawZoneOutline(targetCode, color, lineWidth) {
                            ctx.save()
                            ctx.strokeStyle = color
                            ctx.lineWidth = lineWidth
                            ctx.lineCap = "square"
                            ctx.beginPath()
                            for (let row = 0; row < n; row++) {
                                const y = row * cellH
                                const y2 = Math.min(height, (row + 1) * cellH)
                                for (let col = 0; col < n; col++) {
                                    if (root.gridCodeAt(col, row) !== targetCode)
                                        continue
                                    const x = col * cellW
                                    const x2 = Math.min(width, (col + 1) * cellW)
                                    if (root.gridCodeAt(col, row - 1) !== targetCode) {
                                        ctx.moveTo(x, y); ctx.lineTo(x2, y)
                                    }
                                    if (root.gridCodeAt(col, row + 1) !== targetCode) {
                                        ctx.moveTo(x, y2); ctx.lineTo(x2, y2)
                                    }
                                    if (root.gridCodeAt(col - 1, row) !== targetCode) {
                                        ctx.moveTo(x, y); ctx.lineTo(x, y2)
                                    }
                                    if (root.gridCodeAt(col + 1, row) !== targetCode) {
                                        ctx.moveTo(x2, y); ctx.lineTo(x2, y2)
                                    }
                                }
                            }
                            ctx.stroke()
                            ctx.restore()
                        }

                        const codes = ["A", "B", "C", "D", "E", "F", "G", "H"]
                        for (let c = 0; c < codes.length; c++) {
                            const code = codes[c]
                            if (root.isCodeHighlighted(code) && root.hoveredCode !== code)
                                drawZoneOutline(code, Theme.accent, 2.5)
                        }
                        if (root.hoveredCode.length > 0 && root.hoveredCode !== ".")
                            drawZoneOutline(root.hoveredCode, Theme.gold, 2.8)

                        // Pass 4: bold zone labels positioned on the canonical wiki cells.
                        const anchors = [
                            { code: "A", col: 0.5, row: 6.5 },
                            { code: "B", col: 1.5, row: 1.5 },
                            { code: "C", col: 11.5, row: 0.5 },
                            { code: "D", col: 9.5, row: 1.5 },
                            { code: "E", col: 6.5, row: 5.5 },
                            { code: "F", col: 9.5, row: 5.5 },
                            { code: "G", col: 1.5, row: 11.5 },
                            { code: "H", col: 7.5, row: 9.5 }
                        ]
                        const fontSize = Math.max(10, Math.round(Math.min(cellW, cellH) * 0.56))
                        ctx.font = "bold " + fontSize + "px sans-serif"
                        ctx.textAlign = "center"
                        ctx.textBaseline = "middle"
                        for (let a = 0; a < anchors.length; a++) {
                            const pt = anchors[a]
                            const hi = root.isCodeHighlighted(pt.code)
                            const hov = root.hoveredCode === pt.code
                            const dim = anyHi && !hi && !hov
                            const lx = pt.col * cellW
                            const ly = pt.row * cellH
                            if (onImage) {
                                ctx.lineWidth = 3
                                ctx.strokeStyle = "rgba(0, 0, 0, 0.75)"
                                ctx.strokeText(pt.code, lx, ly)
                                ctx.fillStyle = hov ? "#FDE047" : (hi ? "#FFFFFF" : (dim ? "rgba(255,255,255,0.65)" : "#FFFFFF"))
                            } else {
                                ctx.fillStyle = dim ? Theme.muted : Theme.ink
                            }
                            ctx.fillText(pt.code, lx, ly)
                        }
                    }

                    MouseArea {
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: root.interactiveToggle && root.hoveredCode.length > 0
                                     ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onPositionChanged: mouse => {
                            const col = Math.min(root.gridSize - 1, Math.floor(mouse.x / (width / root.gridViewSize)))
                            const row = Math.min(root.gridSize - 1, Math.floor(mouse.y / (height / root.gridViewSize)))
                            const code = root.gridCodeAt(col, row)
                            root.hoveredCode = (code && code !== ".") ? code : ""
                        }
                        onExited: root.hoveredCode = ""
                        onClicked: mouse => {
                            if (!root.interactiveToggle)
                                return
                            const col = Math.min(root.gridSize - 1, Math.floor(mouse.x / (width / root.gridViewSize)))
                            const row = Math.min(root.gridSize - 1, Math.floor(mouse.y / (height / root.gridViewSize)))
                            const code = root.gridCodeAt(col, row)
                            if (code && code !== ".") {
                                const key = root.spotKeyForCode(code)
                                if (key.length > 0)
                                    root.zoneToggled(key, root.targetContext)
                            }
                        }
                    }
                }
            }
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 2
            columnSpacing: 8
            rowSpacing: 6

            Repeater {
                model: root.palmSpots
                delegate: Rectangle {
                    id: legendCard
                    // Qt boundary: spot map from Market.zoneGuideSpots.
                    required property var modelData
                    readonly property string code: String(modelData.code || "")
                    readonly property string key: root.spotKey(modelData)
                    readonly property bool highlighted: root.isKeyHighlighted(key)
                    readonly property bool hovered: root.hoveredCode === code || legendMouse.containsMouse
                    Layout.fillWidth: true
                    implicitHeight: legendContent.implicitHeight + 10
                    radius: 6
                    color: highlighted ? Theme.mint : (hovered ? Theme.rowHover : Theme.surface)
                    border.color: hovered ? Theme.gold : (highlighted ? Theme.accent : Theme.line)
                    border.width: (highlighted || hovered) ? 1.5 : 1

                    RowLayout {
                        id: legendContent
                        anchors.fill: parent
                        anchors.margins: 5
                        anchors.leftMargin: 8
                        anchors.rightMargin: 8
                        spacing: 8

                        Rectangle {
                            Layout.preferredWidth: 14
                            Layout.preferredHeight: 14
                            Layout.alignment: Qt.AlignVCenter
                            radius: 3
                            color: root.zoneFillColor(legendCard.code, true, false, false, false)
                            border.color: Theme.ink
                            border.width: 1
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Label {
                                Layout.fillWidth: true
                                text: String(legendCard.modelData.label || legendCard.code)
                                color: Theme.ink
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: text.length > 0
                                text: String(legendCard.modelData.hint || "")
                                color: Theme.muted
                                font.pixelSize: 10
                                elide: Text.ElideRight
                            }
                        }
                    }

                    MouseArea {
                        id: legendMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: root.interactiveToggle ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onEntered: root.hoveredCode = legendCard.code
                        onExited: if (root.hoveredCode === legendCard.code) root.hoveredCode = ""
                        onClicked: {
                            if (root.interactiveToggle && legendCard.key.length > 0)
                                root.zoneToggled(legendCard.key, root.targetContext)
                        }
                    }
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: 2
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "zoneGuideCloseButton"
                text: root.words.custom_close || "Zavřít"
                onClicked: root.close()
            }
        }
    }
}
