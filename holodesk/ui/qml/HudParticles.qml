import QtQuick
import QtQuick.Particles
import Holodesk

// Slow drifting motes behind the panel content.
ParticleSystem {
    id: system

    ImageParticle {
        source: "qrc:///particleresources/glowdot.png"
        color: Theme.color.particle
        alpha: Theme.opacity.particle
        colorVariation: 0.08
        entryEffect: ImageParticle.Fade
    }

    Emitter {
        anchors.fill: parent
        emitRate: Theme.motion.particle_rate
        lifeSpan: 7000
        lifeSpanVariation: 2500
        size: 10
        sizeVariation: 6
        endSize: 2
        velocity: AngleDirection {
            angle: 270
            angleVariation: 25
            magnitude: 10
            magnitudeVariation: 6
        }
    }
}
