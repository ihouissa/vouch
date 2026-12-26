"""Print faces for drawing labels, report text and sequence captions."""
from pathlib import Path

from reportlab.pdfbase.pdfmetrics import registerFont
from reportlab.pdfbase.ttfonts import TTFont

FONTS = Path(__file__).resolve().parents[1] / 'ui/node_modules/@expo-google-fonts/inter'
REGULAR = FONTS / '400Regular/Inter_400Regular.ttf'
SEMIBOLD = FONTS / '600SemiBold/Inter_600SemiBold.ttf'

# A Python-only installation can still read and regenerate older studies.
if REGULAR.is_file() and SEMIBOLD.is_file():
    BODY, TITLE = 'Inter', 'Inter-SemiBold'
    registerFont(TTFont(BODY, str(REGULAR)))
    registerFont(TTFont(TITLE, str(SEMIBOLD)))
else:
    BODY, TITLE = 'Helvetica', 'Helvetica-Bold'
