import Foundation

enum SwingMeasurementService {
    struct Vector: Sendable, Equatable { let x: Double; let y: Double }
    static func orientedPoint(visionX: Double, visionY: Double) -> Vector { Vector(x: visionX, y: 1-visionY) }
    static func vector(_ landmark: Landmark, width: Double, height: Double) -> Vector {
        Vector(x: landmark.x * width / height, y: landmark.y)
    }
    static func distance(_ a: Vector, _ b: Vector) -> Double { hypot(b.x-a.x, b.y-a.y) }
    static func vectorAngle(_ a: Vector, _ b: Vector) -> Double? {
        let denominator = hypot(a.x, a.y)*hypot(b.x, b.y)
        guard denominator > 1e-9 else { return nil }
        return acos(max(-1, min(1, (a.x*b.x+a.y*b.y)/denominator)))*180 / .pi
    }
    static func jointAngle(_ a: Vector, _ b: Vector, _ c: Vector) -> Double? {
        vectorAngle(Vector(x: a.x-b.x, y: a.y-b.y), Vector(x: c.x-b.x, y: c.y-b.y))
    }
    static func signedInclination(_ a: Vector, _ b: Vector) -> Double? {
        guard distance(a, b) > 1e-9 else { return nil }
        let angle = atan2(b.y-a.y, b.x-a.x)*180 / .pi
        return (angle + 270).truncatingRemainder(dividingBy: 180)-90
    }
    static func normalizedDisplacement(_ a: Vector, _ b: Vector, reference: Double) -> Double? {
        reference > 1e-6 ? distance(a, b)/reference : nil
    }
    static func interpolate(_ a: Vector, at start: Double, _ b: Vector, at end: Double, time: Double, maxGap: Double = 0.075) -> Vector? {
        guard end > start, end-start <= maxGap, (start...end).contains(time) else { return nil }
        let factor = (time-start)/(end-start)
        return Vector(x: a.x+(b.x-a.x)*factor, y: a.y+(b.y-a.y)*factor)
    }
    static func movementDirection(_ a: Vector, _ b: Vector) -> Double? {
        distance(a, b) > 1e-9 ? atan2(b.y-a.y, b.x-a.x)*180 / .pi : nil
    }
    static func videoRect(width: Double, height: Double, containerWidth: Double, containerHeight: Double) -> (x: Double, y: Double, width: Double, height: Double) {
        let scale = min(containerWidth/width, containerHeight/height)
        return ((containerWidth-width*scale)/2, (containerHeight-height*scale)/2, width*scale, height*scale)
    }
}
