from django.test import SimpleTestCase

from .services import _extract_rtf_text, answer_question_from_text


class AnswerQuestionFromTextTests(SimpleTestCase):
    def test_overview_question_returns_summary_like_response(self):
        text = (
            "Talent design system notes. Use 12px corner radius across cards and dialogs. "
            "Use 16px padding for internal card spacing. Keep shadows very subtle. "
            "Page titles should be concise and action oriented."
        )

        answer = answer_question_from_text("What is inside this doc?", text)

        self.assertIn("12px corner radius", answer)
        self.assertIn("16px padding", answer)

    def test_specific_question_returns_relevant_matching_block(self):
        text = (
            "Project plan for the Talent dashboard.\n\n"
            "The file specifies 12px corner radius and 16px padding inside cards.\n\n"
            "Typography should emphasize short titles and keep shadows very subtle."
        )

        answer = answer_question_from_text("What padding is used inside cards?", text)

        self.assertIn("16px padding", answer)
        self.assertNotIn("could not find a direct answer", answer.lower())

    def test_no_direct_match_falls_back_to_document_overview(self):
        text = (
            "This document describes a hiring workflow for designers. "
            "It covers interview stages, scorecards, and final review steps."
        )

        answer = answer_question_from_text("What API key is mentioned?", text)

        self.assertIn("document overview", answer.lower())
        self.assertIn("hiring workflow", answer.lower())

    def test_rtf_extraction_removes_markup_noise(self):
        raw_rtf = (
            rb"{\rtf1\ansi{\fonttbl{\f0 Times New Roman;}}"
            rb"\viewkind4\uc1\pard\f0\fs24 Talent document summary.\par"
            rb"Use 12px corner radius and 16px spacing.\par}"
        )

        extracted = _extract_rtf_text(raw_rtf)

        self.assertIn("Talent document summary.", extracted)
        self.assertIn("12px corner radius", extracted)
        self.assertNotIn(r"\fonttbl", extracted)

    def test_answer_uses_multiple_relevant_sections_for_whole_file_context(self):
        text = (
            "The onboarding document includes an introduction for new team members.\n\n"
            "Security policy: every uploaded file is encrypted before storage and every access is logged.\n\n"
            "Support policy: admins respond through the secure chat room and can enforce password resets."
        )

        answer = answer_question_from_text("How does this system handle security and support?", text)

        self.assertIn("encrypted before storage", answer)
        self.assertIn("admins respond through the secure chat room", answer)
