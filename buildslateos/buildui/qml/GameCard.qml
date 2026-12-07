import QtQuick

Item {
    id: cardRoot
    width: shell.cardWidth
    height: shell.cardHeight

    property bool isFocused: false
    property string itemId: ""
    property string title: ""
    property string initial: "B"
    property string source: ""
    property string playtimeLabel: ""
    property string cardColor: "#1e293b"
    property string gridUrl: ""
    property bool favorite: false

    readonly property bool isMoving: itemId.length > 0 && itemId === shell.movingCardId

    signal clicked()
    signal doubleClicked()

    z: (isFocused || isMoving) ? 10 : 1

    readonly property bool hasArt: coverImage.status === Image.Ready
    readonly property bool showPlaytimeBelow: {
        if (playtimeLabel.length === 0)
            return false
        if (shell.playtimeOnCards === "always")
            return true
        if (shell.playtimeOnCards === "never")
            return false
        return isFocused
    }
    readonly property bool showTitleOverlay: {
        if (!hasArt)
            return true
        if (shell.titlePlacement === "always")
            return true
        return false
    }

    // Compositor-only transform + opacity matching exact v0.5.8 card focus feel
    scale: isFocused ? shell.focusScale : 0.95
    opacity: isFocused ? 1.0 : shell.unfocusedDim

    Behavior on scale {
        NumberAnimation { duration: 170; easing.type: Easing.OutCubic }
    }
    Behavior on opacity {
        NumberAnimation { duration: 170; easing.type: Easing.OutCubic }
    }

    // Very faint soft outer glow using stacked transparent rounded border rings (zero blur shaders, zero solid band)
    Repeater {
        model: (cardRoot.isFocused && shell.focusGlow > 0) ? 3 : 0
        delegate: Rectangle {
            required property int index
            readonly property real pad: shell.focusBorderWidth + (index + 1) * 4
            anchors.fill: parent
            anchors.margins: -pad
            radius: shell.cardRadius + pad
            color: "transparent"
            border.width: 5
            border.color: index === 0 ? shell.focusBorderColor : shell.accent2Color
            opacity: index === 0 ? 0.14 : (index === 1 ? 0.07 : 0.03)
        }
    }

    // Card artwork body clipped cleanly to shell.cardRadius via image://buildui/rounded
    Item {
        id: cardBody
        anchors.fill: parent

        // Fallback tinted gradient when cover artwork is absent or loading
        Rectangle {
            anchors.fill: parent
            radius: shell.cardRadius
            visible: !cardRoot.hasArt
            gradient: Gradient {
                GradientStop { position: 0.0; color: cardRoot.cardColor }
                GradientStop { position: 1.0; color: shell.surfaceColor }
            }

            Text {
                anchors.centerIn: parent
                anchors.verticalCenterOffset: -18
                text: cardRoot.initial
                color: Qt.rgba(1, 1, 1, 0.24)
                font.pixelSize: 64
                font.weight: Font.Black
            }
        }

        // Portrait 2:3 cover art rounded at exact shell.cardRadius via QPainterPath mask (zero square corners)
        Image {
            id: coverImage
            anchors.fill: parent
            source: cardRoot.gridUrl.length > 0
                    ? shell.maskedRoundedUrl(cardRoot.gridUrl, shell.cardWidth, shell.cardHeight, shell.cardRadius)
                    : ""
            fillMode: Image.PreserveAspectFit
            asynchronous: true
            cache: true
            smooth: true
            sourceSize: Qt.size(Math.max(120, Math.round(shell.cardWidth * 2)), Math.max(180, Math.round(shell.cardHeight * 2)))
        }

        // Bottom gradient ONLY when title is shown on card (missing art or "always" mode)
        Rectangle {
            visible: cardRoot.showTitleOverlay
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            height: 92
            radius: shell.cardRadius
            gradient: Gradient {
                GradientStop { position: 0.0; color: "transparent" }
                GradientStop { position: 1.0; color: Qt.rgba(0.03, 0.04, 0.07, 0.90) }
            }
        }

        // Exact v0.5.8 top-left uppercase dark source badge (`STEAM`, `GOG`, `EPIC`, etc.)
        Rectangle {
            visible: cardRoot.source.length > 0
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.leftMargin: 10
            anchors.topMargin: 10
            width: badgeTxt.implicitWidth + 14
            height: 20
            radius: 6
            color: Qt.rgba(0.04, 0.05, 0.08, 0.62)

            Text {
                id: badgeTxt
                anchors.centerIn: parent
                text: cardRoot.source.toUpperCase()
                color: Qt.rgba(1, 1, 1, 0.92)
                font.pixelSize: 10
                font.weight: Font.Bold
                font.letterSpacing: 0.6
            }
        }

        // Exact v0.5.8 top-right gold favorite star
        Text {
            visible: cardRoot.favorite
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.rightMargin: 10
            anchors.topMargin: 6
            text: "\u2605"
            color: "#fbbf24"
            font.pixelSize: 15
            style: Text.Outline
            styleColor: Qt.rgba(0, 0, 0, 0.72)
        }

        // Title overlay ONLY when cover art is missing (matches v0.5.8 `.title-auto.has-art`)
        Text {
            visible: cardRoot.showTitleOverlay
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: 10
            text: cardRoot.title
            color: "#f4f6fb"
            font.pixelSize: 13
            font.weight: Font.DemiBold
            maximumLineCount: 2
            wrapMode: Text.WordWrap
            elide: Text.ElideRight
        }
    }

    // Thin outer focus ring (`border.width: shell.focusBorderWidth`, transparent center) hugging rounded cover corners
    Rectangle {
        id: focusRing
        z: 5
        visible: cardRoot.isFocused || cardRoot.isMoving
        anchors.fill: parent
        anchors.margins: -shell.focusBorderWidth
        radius: shell.cardRadius + shell.focusBorderWidth
        color: "transparent"
        border.width: cardRoot.isMoving ? Math.max(4, shell.focusBorderWidth) : shell.focusBorderWidth
        border.color: cardRoot.isMoving ? shell.accent2Color : shell.focusBorderColor
    }

    Rectangle {
        visible: cardRoot.isMoving
        z: 6
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: -14
        width: movTxt.implicitWidth + 16
        height: 22
        radius: 11
        color: shell.accent2Color
        Text {
            id: movTxt
            anchors.centerIn: parent
            text: "\u2194 MOVING"
            color: "#ffffff"
            font.pixelSize: 10
            font.weight: Font.Bold
        }
    }

    // Exact v0.5.8 playtime centered directly BELOW the focused card frame (`48h played`)
    Text {
        visible: cardRoot.showPlaytimeBelow
        anchors.top: parent.bottom
        anchors.topMargin: 10 + (cardRoot.isFocused ? shell.focusBorderWidth : 0)
        anchors.horizontalCenter: parent.horizontalCenter
        text: cardRoot.playtimeLabel
        color: shell.accentColor
        opacity: 0.92
        font.pixelSize: 12
        font.weight: Font.Medium
        style: Text.Outline
        styleColor: Qt.rgba(0, 0, 0, 0.65)
    }

    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        onClicked: cardRoot.clicked()
        onDoubleClicked: cardRoot.doubleClicked()
    }
}
