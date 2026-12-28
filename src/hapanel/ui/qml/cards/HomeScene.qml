import QtQuick
import QtQuick3D

// The picture of the home card: every box of `card.homeBoxes` as one built-in cube, seen by an
// orthographic camera that never moves. Home3D.qml loads this file, and only when the window
// draws with OpenGL. Shadows and anti-aliasing are off, each written out although it is the
// default: no light casts a shadow, no box casts or receives one, and the scene has no
// multisampling, no supersampling, no temporal or specular anti-aliasing and no ambient
// occlusion. `smooth` is off as well: the card layer stretches the scene's picture when the
// display scale is not 1, and that takes the nearest pixel instead of blending neighbours.
// Nothing here moves, so the scene is drawn again only when the card changes.
// One scene unit is one pixel of the card: the boxes come in metres (x to the right, z toward
// the viewer, y up, which are the axes of Qt Quick 3D) and one node scales them by
// `card.homeScale` about the plan point (`homeX`, `homeZ`), which lands on the card's centre.
// The camera looks at that point from `homeYaw` degrees to the right of the front and
// `homePitch` degrees up. The light and the sizes here are UNVERIFIED on the real panel.
View3D {
    id: root

    property QtObject card: null
    readonly property real yaw: (card ? card.homeYaw : 0) * Math.PI / 180
    readonly property real pitch: (card ? card.homePitch : 0) * Math.PI / 180
    readonly property real distance: width + height  // farther than any box of the card is deep

    readonly property var lamps: card ? card.homeLamps : []
    readonly property var glows: card ? card.homeGlows : []
    readonly property var screens: card ? card.homeScreens : []
    readonly property var none: ({
        round: false, color: "#000000", level: 0, on: false, yaw: 0, x: 0, y: 0, z: 0,
        sx: 0, sy: 0, sz: 0, w: 0, d: 0, h: 0, u: 0, v: 0, su: 1, sv: 1
    })  // for an object whose entry is gone, until the number of objects follows

    objectName: "homeScene"
    smooth: false
    camera: eye

    environment: SceneEnvironment {
        backgroundMode: SceneEnvironment.Transparent
        antialiasingMode: SceneEnvironment.NoAA
        temporalAAEnabled: false
        specularAAEnabled: false
        aoEnabled: false
    }

    OrthographicCamera {
        id: eye

        x: root.distance * Math.sin(root.yaw) * Math.cos(root.pitch)
        y: root.distance * Math.sin(root.pitch)
        z: root.distance * Math.cos(root.yaw) * Math.cos(root.pitch)
        eulerRotation.x: root.card ? -root.card.homePitch : 0
        eulerRotation.y: root.card ? root.card.homeYaw : 0
        clipNear: 1
        clipFar: 2 * root.distance
    }

    DirectionalLight {
        eulerRotation.x: -50
        eulerRotation.y: 20
        ambientColor: "#808080"
        castsShadow: false
    }

    Node {
        scale.x: root.card ? root.card.homeScale : 0
        scale.y: root.card ? root.card.homeScale : 0
        scale.z: root.card ? root.card.homeScale : 0

        Node {
            x: root.card ? -root.card.homeX : 0
            z: root.card ? -root.card.homeZ : 0

            Repeater3D {
                model: root.card ? root.card.homeBoxes : []

                Model {
                    source: "#Cube"  // 100 units a side
                    x: modelData.x
                    y: modelData.y
                    z: modelData.z
                    scale.x: modelData.sx / 100
                    scale.y: modelData.sy / 100
                    scale.z: modelData.sz / 100
                    castsShadows: false
                    receivesShadows: false
                    materials: PrincipledMaterial {
                        baseColor: modelData.color
                        roughness: 0.85
                        metalness: 0
                    }
                }
            }

            // The states. Each model is a number, not the list: a new state then changes the
            // values of the objects that are there instead of making every object again.
            Repeater3D {
                model: root.lamps.length

                Node {
                    id: fixture

                    readonly property var lamp: root.lamps.slice(index, index + 1).pop() || root.none
                    readonly property color tone: lamp.color
                    readonly property real strength: lamp.level > 0 ? 1 : 0

                    x: lamp.x
                    y: lamp.y
                    z: lamp.z
                    eulerRotation.y: lamp.yaw
                    scale.x: lamp.sx / 100
                    scale.y: lamp.sy / 100
                    scale.z: lamp.sz / 100

                    PrincipledMaterial {
                        id: bulb

                        baseColor: fixture.strength > 0 ? "#000000" : "#8d93a3"
                        // The factor is linear light, a colour is not.
                        emissiveFactor.x: fixture.strength * Math.pow(fixture.tone.r, 2.2)
                        emissiveFactor.y: fixture.strength * Math.pow(fixture.tone.g, 2.2)
                        emissiveFactor.z: fixture.strength * Math.pow(fixture.tone.b, 2.2)
                        roughness: 0.85
                        metalness: 0
                    }

                    Model {
                        source: "#Sphere"
                        visible: fixture.lamp.round
                        castsShadows: false
                        receivesShadows: false
                        materials: bulb
                    }

                    Model {
                        source: "#Cube"
                        visible: !fixture.lamp.round
                        castsShadows: false
                        receivesShadows: false
                        materials: bulb
                    }
                }
            }

            Repeater3D {
                model: root.screens.length

                Model {
                    readonly property var screen: root.screens.slice(index, index + 1).pop() || root.none
                    source: "#Cube"
                    x: screen.x
                    y: screen.y
                    z: screen.z
                    eulerRotation.y: screen.yaw
                    scale.x: (screen.w + 0.08) / 100
                    scale.y: (screen.h + 0.08) / 100
                    scale.z: 0.05 / 100
                    castsShadows: false
                    receivesShadows: false
                    materials: PrincipledMaterial {
                        baseColor: "#2b2f3a"
                        roughness: 0.85
                        metalness: 0
                    }

                    Model {
                        source: "#Rectangle"
                        z: 52  // just before the front of the case, in units of the scaled cube
                        scale.x: screen.w / (screen.w + 0.08)
                        scale.y: screen.h / (screen.h + 0.08)
                        castsShadows: false
                        receivesShadows: false
                        materials: PrincipledMaterial {
                            baseColor: screen.on ? "#000000" : "#0c0e14"
                            emissiveFactor.x: screen.on ? 0.4 : 0
                            emissiveFactor.y: screen.on ? 0.57 : 0
                            emissiveFactor.z: screen.on ? 1 : 0
                            roughness: 0.4
                            metalness: 0
                        }
                    }
                }
            }

            Repeater3D {
                model: root.glows.length

                Model {
                    readonly property var glow: root.glows.slice(index, index + 1).pop() || root.none
                    source: "#Rectangle"
                    visible: glow.level > 0
                    x: glow.x
                    y: 0.01
                    z: glow.z
                    eulerRotation.x: -90
                    scale.x: glow.w / 100
                    scale.y: glow.d / 100
                    castsShadows: false
                    receivesShadows: false
                    materials: PrincipledMaterial {
                        lighting: PrincipledMaterial.NoLighting
                        alphaMode: PrincipledMaterial.Blend
                        baseColor: glow.color
                        opacity: 0.35 + 0.6 * glow.level
                        baseColorMap: Texture {
                            source: "glow.png"
                            tilingModeHorizontal: Texture.ClampToEdge
                            tilingModeVertical: Texture.ClampToEdge
                            scaleU: glow.su
                            scaleV: glow.sv
                            positionU: glow.u
                            positionV: glow.v
                        }
                    }
                }
            }
        }
    }
}
