// Written by samples/demo.py from the finished check in samples/reports. Don't edit.
export default {
 "model": "claude-sonnet-5-6",
 "blocks": [
  {
   "kind": "head",
   "place": "Heading “Results summary: Microsoft and Procter & Gamble, fiscal 2026”",
   "pieces": [
    "Results summary: Microsoft and Procter & Gamble, fiscal 2026"
   ]
  },
  {
   "kind": "head",
   "place": "Heading “Microsoft”",
   "pieces": [
    "Microsoft"
   ]
  },
  {
   "kind": "text",
   "place": "Paragraph 3",
   "pieces": [
    "Microsoft's revenue grew ",
    1,
    " to ",
    2,
    " in fiscal 2026. Operating income for fiscal 2026 was ",
    3,
    ", and diluted earnings per share were ",
    4,
    "."
   ]
  },
  {
   "kind": "text",
   "place": "Paragraph 4",
   "pieces": [
    "The United States accounted for ",
    5,
    " of Microsoft's revenue in fiscal 2026, going by the country table in the segment note. We assume that Microsoft's capital spending will exceed ",
    6,
    " in fiscal 2027."
   ]
  },
  {
   "kind": "head",
   "place": "Heading “Procter & Gamble”",
   "pieces": [
    "Procter & Gamble"
   ]
  },
  {
   "kind": "text",
   "place": "Paragraph 6",
   "pieces": [
    "P&G's long-lived assets in the United States exceeded those abroad by ",
    7,
    " at June 30, 2026. On the Core basis, P&G's selling, general and administrative expense was ",
    8,
    " of net sales in fiscal 2026."
   ]
  },
  {
   "kind": "text",
   "place": "Paragraph 7",
   "pieces": [
    "Procter & Gamble, amounts in millions of US dollars:"
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 1, column 2",
   "pieces": [
    "Fiscal 2026"
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 2, column 1",
   "pieces": [
    "Net sales"
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 2, column 2",
   "pieces": [
    9
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 3, column 1",
   "pieces": [
    "Cash flow from operating activities"
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 3, column 2",
   "pieces": [
    10
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 4, column 1",
   "pieces": [
    "Dividends paid to shareholders"
   ]
  },
  {
   "kind": "cell",
   "place": "Table 1, row 4, column 2",
   "pieces": [
    11
   ]
  },
  {
   "kind": "text",
   "place": "Paragraph 8",
   "pieces": [
    "SAMPLE: an invented draft about real filings. Mistakes were put in on purpose."
   ]
  }
 ],
 "figures": [
  {
   "id": 1,
   "before": "",
   "number": "17.8",
   "after": "%",
   "status": "right",
   "sum": "(331,839/281,724-1)*100",
   "parts": [
    [
     0,
     0
    ],
    [
     0,
     1
    ],
    null,
    null
   ],
   "rows": [
    {
     "label": "Total revenue",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Year Ended June 30,",
     "cells": [
      "331,839",
      "281,724",
      "245,122"
     ],
     "used": [
      0,
      1
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "INCOME STATEMENTS",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    }
   ],
   "says": "Revenue rose from $281,724 million to $331,839 million, which is 17.8%."
  },
  {
   "id": 2,
   "before": "$",
   "number": "331.8",
   "after": " billion",
   "status": "right",
   "sum": "331,839/1000",
   "parts": [
    [
     0,
     0
    ],
    null
   ],
   "rows": [
    {
     "label": "Total revenue",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Year Ended June 30,",
     "cells": [
      "331,839",
      "281,724",
      "245,122"
     ],
     "used": [
      0
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "INCOME STATEMENTS",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    }
   ],
   "says": "Fiscal 2026 revenue of $331,839 million rounds to $331.8 billion."
  },
  {
   "id": 3,
   "before": "$",
   "number": "128.5",
   "after": " billion",
   "status": "wrong",
   "sum": "155,237/1000",
   "parts": [
    [
     0,
     0
    ],
    null
   ],
   "rows": [
    {
     "label": "Operating income",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Year Ended June 30,",
     "cells": [
      "155,237",
      "128,528",
      "109,433"
     ],
     "used": [
      0
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "INCOME STATEMENTS",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    }
   ],
   "says": "The draft gives fiscal 2025 operating income ($128,528 million) as the fiscal 2026 figure. The printed figure stands in: Operating income under SUMMARY RESULTS OF OPERATIONS, column 2025."
  },
  {
   "id": 4,
   "before": "$",
   "number": "17.95",
   "after": "",
   "status": "right",
   "sum": "17.95",
   "parts": [
    [
     0,
     0
    ]
   ],
   "rows": [
    {
     "label": "Diluted earnings per share",
     "heads": [
      "2026",
      "2025",
      "2024",
      "Percentage Change 2026 Versus 2025",
      "Percentage Change 2025 Versus 2024"
     ],
     "corner": "(In millions, except percentages and per share amounts)",
     "cells": [
      "$17.95",
      "$13.64",
      "$11.80",
      "32%",
      "16%"
     ],
     "used": [
      0
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "NON-GAAP FINANCIAL MEASURES",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    }
   ],
   "says": "GAAP diluted earnings per share for fiscal 2026 were $17.95."
  },
  {
   "id": 5,
   "before": "",
   "number": "51.5",
   "after": "%",
   "status": "right",
   "sum": "170,794/331,839*100",
   "parts": [
    [
     0,
     0
    ],
    [
     1,
     0
    ],
    null
   ],
   "rows": [
    {
     "label": "United States (a)",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Year Ended June 30,",
     "cells": [
      "$170,794",
      "$144,546",
      "$124,704"
     ],
     "used": [
      0
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "NOTE 18 — SEGMENT INFORMATION AND GEOGRAPHIC DATA",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    },
    {
     "label": "Total",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Year Ended June 30,",
     "cells": [
      "$331,839",
      "$281,724",
      "$245,122"
     ],
     "used": [
      0
     ],
     "filing": "Microsoft 10-K for the year to 2026-06-30",
     "section": "NOTE 18 — SEGMENT INFORMATION AND GEOGRAPHIC DATA",
     "url": "https://www.sec.gov/Archives/edgar/data/789019/000119312526323660/msft-20260630.htm"
    }
   ],
   "says": "U.S. revenue of $170,794 million is 51.5% of the $331,839 million total."
  },
  {
   "id": 6,
   "before": "$",
   "number": "150",
   "after": " billion",
   "status": "needs a person",
   "sum": null,
   "parts": [],
   "rows": [],
   "says": "This is the authors' own assumption about fiscal 2027, which these filings can't settle."
  },
  {
   "id": 7,
   "before": "$",
   "number": "240",
   "after": " million",
   "status": "wrong",
   "sum": "(13.9-11.5)*1000",
   "parts": [
    [
     0,
     0
    ],
    [
     1,
     0
    ],
    null
   ],
   "rows": [
    {
     "label": "United States",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Fiscal years ended June 30",
     "cells": [
      "$13.9",
      "$12.6",
      "$12.0"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "SEGMENT INFORMATION",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    },
    {
     "label": "International",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Fiscal years ended June 30",
     "cells": [
      "$11.5",
      "$11.3",
      "$10.2"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "SEGMENT INFORMATION",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    }
   ],
   "says": "The difference between $13.9 billion and $11.5 billion is about $2.4 billion, so the draft is out by a factor of ten (the filing's inputs are rounded to $0.1 billion)."
  },
  {
   "id": 8,
   "before": "",
   "number": "27.5",
   "after": "%",
   "status": "wrong",
   "sum": "23,608/87,032*100",
   "parts": [
    [
     0,
     3
    ],
    [
     1,
     0
    ],
    null
   ],
   "rows": [
    {
     "label": "Selling, general and administrative expense",
     "heads": [
      "As Reported (GAAP)",
      "Incremental Restructuring",
      "Glad Joint Venture Agreement",
      "Core (Non-GAAP)"
     ],
     "corner": "Fiscal Year Ended June 30, 2026",
     "cells": [
      "23,922",
      "(313)",
      "—",
      "23,608"
     ],
     "used": [
      3
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "SEGMENT RESULTS",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    },
    {
     "label": "NET SALES",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Amounts in millions except per share amounts; fiscal years ended June 30",
     "cells": [
      "$87,032",
      "$84,284",
      "$84,039"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "Consolidated Statements of Earnings",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    }
   ],
   "says": "27.5% is the GAAP ratio, whereas Core SG&A of $23,608 million is 27.1% of net sales."
  },
  {
   "id": 9,
   "before": "$",
   "number": "87,032",
   "after": "",
   "status": "right",
   "sum": "87,032",
   "parts": [
    [
     0,
     0
    ]
   ],
   "rows": [
    {
     "label": "NET SALES",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Amounts in millions except per share amounts; fiscal years ended June 30",
     "cells": [
      "$87,032",
      "$84,284",
      "$84,039"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "Consolidated Statements of Earnings",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    }
   ],
   "says": "Fiscal 2026 net sales were $87,032 million."
  },
  {
   "id": 10,
   "before": "",
   "number": "19,565",
   "after": "",
   "status": "wrong",
   "sum": "19,556",
   "parts": [
    [
     0,
     0
    ]
   ],
   "rows": [
    {
     "label": "TOTAL OPERATING ACTIVITIES",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Amounts in millions; fiscal years ended June 30",
     "cells": [
      "19,556",
      "17,817",
      "19,846"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "Consolidated Statements of Cash Flows",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    }
   ],
   "says": "The last two digits are transposed: the filing shows 19,556, not 19,565."
  },
  {
   "id": 11,
   "before": "",
   "number": "10,232",
   "after": "",
   "status": "right",
   "sum": "abs(-10,232)",
   "parts": [
    [
     0,
     0
    ]
   ],
   "rows": [
    {
     "label": "Dividends to shareholders",
     "heads": [
      "2026",
      "2025",
      "2024"
     ],
     "corner": "Amounts in millions; fiscal years ended June 30",
     "cells": [
      "(10,232)",
      "(9,872)",
      "(9,312)"
     ],
     "used": [
      0
     ],
     "filing": "Procter & Gamble 10-K for the year to 2026-06-30",
     "section": "Consolidated Statements of Cash Flows",
     "url": "https://www.sec.gov/Archives/edgar/data/80424/000008042426000103/pg-20260630.htm"
    }
   ],
   "says": "Dividends to shareholders in fiscal 2026 were $10,232 million."
  }
 ]
};
