import QtQuick

Item {
    id: root
    property bool activeZone: false
    property int focusedIndex: 0
    signal requestSettings()

    implicitHeight: 78
    implicitWidth: dockCapsule.implicitWidth

    function activateIndex(idx) {
        var list = shell.dockEntries
        if (idx < 0 || idx >= list.length)
            return
        var entry = list[idx]
        if (entry.id === "settings") {
            root.requestSettings()
        } else {
            shell.activateDockItem(entry.id, entry.filter || "", entry.kind || "store")
        }
    }

    // Exact v0.5.8 floating dock capsule (`padding: 12px 20px; border-radius: 30px; gap: 14px`)
    // When dock zone is focused, lifts slightly and scales up to 1.06
    Rectangle {
        id: dockCapsule
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.verticalCenter: parent.verticalCenter
        anchors.verticalCenterOffset: root.activeZone ? -8 : 0
        height: 78
        implicitWidth: dockRow.implicitWidth + 40
        width: implicitWidth
        radius: 30
        color: shell.panelColor
        border.width: 1
        border.color: root.activeZone ? shell.accentColor : shell.glassBorderColor

        scale: root.activeZone ? 1.06 : 1.0
        Behavior on scale {
            NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
        }
        Behavior on anchors.verticalCenterOffset {
            NumberAnimation { duration: 180; easing.type: Easing.OutCubic }
        }

        Row {
            id: dockRow
            anchors.centerIn: parent
            spacing: 14

            Repeater {
                model: shell.dockEntries

                delegate: Row {
                    id: delegateItem
                    required property var modelData
                    required property int index

                    spacing: 14
                    height: 54
                    z: btnWrap.isLifted ? 20 : 1

                    // Exact v0.5.8 `.sep` vertical divider between pinned apps and storefront/tool buttons
                    Rectangle {
                        visible: Boolean(delegateItem.modelData.sepBefore)
                        anchors.verticalCenter: parent.verticalCenter
                        width: 2
                        height: 32
                        radius: 1
                        color: shell.glassBorderColor
                    }

                    Item {
                        id: btnWrap
                        readonly property var entry: delegateItem.modelData
                        readonly property int entryIndex: delegateItem.index
                        readonly property bool isFocused: root.activeZone && root.focusedIndex === entryIndex
                        readonly property bool isHovered: dockMouse.containsMouse
                        readonly property bool isLifted: isFocused || isHovered
                        readonly property bool isPinned: entry.kind === "pinned"
                        readonly property bool isPinnedGame: isPinned && entry.itemType === "game"

                        width: 54
                        height: 54

                        // Floating tooltip directly above THIS dock button (matches v0.5.8 `.dk .lb`)
                        Rectangle {
                            visible: btnWrap.isLifted
                            anchors.horizontalCenter: parent.horizontalCenter
                            anchors.bottom: btnCircle.top
                            anchors.bottomMargin: 12
                            width: lblTxt.implicitWidth + 20
                            height: 26
                            radius: 13
                            color: shell.panelColor
                            border.width: 1
                            border.color: shell.glassBorderColor
                            z: 30

                            Text {
                                id: lblTxt
                                anchors.centerIn: parent
                                text: btnWrap.entry.label
                                color: shell.fgColor
                                font.pixelSize: 12
                                font.weight: Font.Medium
                            }
                        }

                        // Outer focus ring matching v0.5.8 `.dk.focus` (`box-shadow: 0 0 0 3px var(--gap), 0 0 0 6px var(--accent)`)
                        Rectangle {
                            visible: btnWrap.isFocused
                            anchors.centerIn: btnCircle
                            width: btnCircle.width + 8
                            height: btnCircle.height + 8
                            radius: btnWrap.isPinnedGame ? 20 : 31
                            color: "transparent"
                            border.width: 2
                            border.color: shell.accentColor
                            scale: btnCircle.scale
                        }

                        // Single circular button (storefront/tool/pinned-app) or rounded tile (pinned-game)
                        Rectangle {
                            id: btnCircle
                            width: 54
                            height: 54
                            anchors.horizontalCenter: parent.horizontalCenter
                            y: btnWrap.isLifted ? -10 : 0
                            radius: btnWrap.isPinnedGame ? 16 : 27
                            color: btnWrap.isPinned
                                   ? (pinnedImg.status === Image.Ready ? "transparent" : btnWrap.entry.cardColor)
                                   : shell.panelColor
                            border.width: btnWrap.isFocused ? 2 : 1
                            border.color: btnWrap.isFocused ? shell.accentColor : shell.glassBorderColor

                            scale: btnWrap.isLifted ? 1.22 : 1.0
                            Behavior on scale {
                                NumberAnimation { duration: 150; easing.type: Easing.OutCubic }
                            }
                            Behavior on y {
                                NumberAnimation { duration: 150; easing.type: Easing.OutCubic }
                            }

                            // Subtle v0.5.8 tinted accent gradient inside circular storefront/tool discs (same radius -> zero square backing)
                            Rectangle {
                                anchors.fill: parent
                                radius: btnCircle.radius
                                visible: !btnWrap.isPinned
                                opacity: btnWrap.isLifted ? 0.24 : 0.14
                                gradient: Gradient {
                                    orientation: Gradient.Horizontal
                                    GradientStop { position: 0.0; color: shell.accentColor }
                                    GradientStop { position: 1.0; color: shell.accent2Color }
                                }
                            }

                            // Pinned item circular/rounded cover artwork (`image://buildui/circle` or `rounded`)
                            Image {
                                id: pinnedImg
                                visible: btnWrap.isPinned && btnWrap.entry.iconUri.length > 0
                                anchors.fill: parent
                                source: btnWrap.isPinned ? btnWrap.entry.iconUri : ""
                                fillMode: Image.PreserveAspectFit
                                asynchronous: true
                                cache: true
                                smooth: true
                                sourceSize: Qt.size(108, 108)
                            }

                            Text {
                                visible: btnWrap.isPinned && pinnedImg.status !== Image.Ready
                                anchors.centerIn: parent
                                text: btnWrap.entry.initial
                                color: "#ffffff"
                                font.pixelSize: 20
                                font.weight: Font.Bold
                            }

                            // Two-tone SVG icon for storefronts, Add Apps & Games, and Settings
                            Image {
                                visible: !btnWrap.isPinned
                                anchors.centerIn: parent
                                width: btnWrap.entry.iconSize || 30
                                height: btnWrap.entry.iconSize || 30
                                source: btnWrap.isPinned ? "" : btnWrap.entry.iconUri
                                sourceSize: Qt.size(64, 64)
                                fillMode: Image.PreserveAspectFit
                                smooth: true
                            }
                        }

                        MouseArea {
                            id: dockMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.activateIndex(btnWrap.entryIndex)
                        }
                    }
                }
            }
        }
    }
}
