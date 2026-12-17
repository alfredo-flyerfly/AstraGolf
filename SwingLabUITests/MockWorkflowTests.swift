import XCTest

@MainActor
final class MockWorkflowTests: XCTestCase {
    func testMockVideoToSavedReport() throws {
        let app = XCUIApplication()
        app.launchArguments = ["--ui-test-video", "-mock", "YES"]
        app.launch()
        let analyze = app.buttons["analyzeSwing"]
        XCTAssertTrue(analyze.waitForExistence(timeout: 15))
        analyze.tap()
        let run = app.buttons["runAnalysis"]
        XCTAssertTrue(app.buttons["chooseVideo"].waitForExistence(timeout: 15))
        for _ in 0..<5 where !run.exists || !run.isHittable { app.swipeUp() }
        XCTAssertTrue(run.waitForExistence(timeout: 5))
        XCTAssertTrue(run.isEnabled)
        run.tap()
        let banner = app.staticTexts["SIMULATED REPORT · Your swing was not assessed"]
        XCTAssertTrue(banner.waitForExistence(timeout: 90))
        XCTAssertTrue(app.buttons["Play"].exists)
        let attachment = XCTAttachment(screenshot: app.screenshot())
        attachment.name = "Mock report after real video processing"
        attachment.lifetime = .keepAlways
        add(attachment)
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.staticTexts["SIMULATED"].firstMatch.waitForExistence(timeout: 10))
        let history = app.buttons.matching(NSPredicate(format:"identifier BEGINSWITH %@", "history-")).firstMatch
        XCTAssertTrue(history.exists)
        history.tap()
        XCTAssertTrue(banner.waitForExistence(timeout: 10))
    }
}
