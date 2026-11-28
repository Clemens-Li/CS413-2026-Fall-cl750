import unittest

from MySolution.solver import QueenSolver


def collect(stream):
    events = []
    while True:
        event = stream.next_event()
        if event is None:
            break
        events.append(event)
    return events


class QueenSolverTests(unittest.TestCase):
    def setUp(self):
        self.solver = QueenSolver()

    def test_lambda3_safety_same_row_both_diagonals_and_safe_choice(self):
        self.assertFalse(self.solver.is_safe(3, (3,)))
        self.assertFalse(self.solver.is_safe(3, (2,)))
        self.assertFalse(self.solver.is_safe(1, (2,)))
        self.assertTrue(self.solver.is_safe(4, (0, 2)))
        self.assertTrue(self.solver.is_safe(2, (0,)))

    def test_open_and_bounded_prefix_leave_stream_tails_unforced(self):
        stream = self.solver.open(10)
        self.assertEqual(stream.forced_cells, 0)
        self.assertFalse(stream.pending_cell_forced)

        prefix = []
        for expected_count in range(1, 33):
            event = stream.next_event()
            self.assertIsNotNone(event)
            prefix.append(event)
            self.assertEqual(stream.forced_cells, expected_count)
            self.assertFalse(stream.pending_cell_forced)
        self.assertEqual(prefix[0], {
            "event": "try",
            "column": 0,
            "row": 0,
            "board": [],
        })

    def test_four_queens_cps_success_failure_and_event_snapshots(self):
        events = collect(self.solver.open(4))
        names = [event["event"] for event in events]
        self.assertIn("try", names)
        self.assertIn("place", names)
        self.assertIn("reject", names)
        self.assertIn("backtrack", names)
        self.assertIn("solution", names)
        self.assertEqual(names[-1], "done")
        self.assertEqual(names.count("done"), 1)
        self.assertEqual(events[:5], [
            {"event": "try", "column": 0, "row": 0, "board": []},
            {"event": "place", "column": 0, "row": 0, "board": [0]},
            {"event": "try", "column": 0, "row": 1, "board": [0]},
            {"event": "reject", "column": 0, "row": 1, "board": [0]},
            {"event": "try", "column": 1, "row": 1, "board": [0]},
        ])

        solutions = [tuple(event["board"]) for event in events
                     if event["event"] == "solution"]
        self.assertEqual(solutions, [(1, 3, 0, 2), (2, 0, 3, 1)])
        for index, event in enumerate(events[:-1]):
            if event["event"] == "backtrack" and event["column"] < 3:
                following = events[index + 1]
                self.assertEqual(following["event"], "try")
                self.assertEqual(following["row"], event["row"])
                self.assertEqual(following["column"], event["column"] + 1)
            if event["event"] in {"try", "place", "reject", "backtrack"}:
                self.assertEqual(len(event["board"]), event["row"]
                                 + (event["event"] == "place"))

    def test_eight_queens_all_distinct_valid_boards_and_deterministic_order(self):
        events = collect(self.solver.open(8))
        solutions = [
            tuple(event["board"])
            for event in events
            if event["event"] == "solution"
        ]
        self.assertEqual(len(solutions), 92)
        self.assertEqual(len(set(solutions)), 92)
        self.assertEqual(solutions, sorted(solutions))
        self.assertEqual(solutions[0], (0, 4, 7, 5, 2, 6, 1, 3))
        self.assertEqual(solutions[-1], (7, 3, 0, 2, 5, 1, 6, 4))
        for board in solutions:
            self.assertEqual(len(board), 8)
            for row, column in enumerate(board):
                self.assertTrue(self.solver.is_safe(column, board[:row]))
        self.assertEqual(events[-1], {"event": "done"})
        self.assertEqual(sum(event["event"] == "done" for event in events), 1)


if __name__ == "__main__":
    unittest.main()
