import re
class extractOP:
    FIELD_ALIASES = {
        "quantity": ["Quantity"],
        "price": ["Price", "Unit Price", "Selling Price"],
        "cost": ["Cost", "Unit Cost", "Extended Cost", "Total Cost"],
        "extended cost": ["Extended Cost", "Total Cost"],
        "revenue": ["Revenue", "Sales", "Extended Selling", "Selling Amount"],
        "sales": ["Sales", "Revenue", "Extended Selling", "Selling Amount"],
        "extended selling": ["Extended Selling", "Revenue", "Sales", "Selling Amount"],
        "margin": ["Extended Margin", "Profit", "Margin Dollars", "Gross Profit"],
        "profit": ["Profit", "Extended Margin", "Margin Dollars", "Gross Profit"],
        "gross margin": ["Gross Margin %", "Gross Margin Percent"],
        "gross margin percent": ["Gross Margin %", "Gross Margin Percent"],
        "gross margin %": ["Gross Margin %", "Gross Margin Percent"],
    }

    def __init__(self, data_list, question=None, extract_target=None):
        self.data_list = data_list
        if type(self.data_list) == dict:
            self.data_list = list(self.data_list.values())

        self.question = (question or "").lower()
        self.extract_target = extract_target or self._infer_target_from_question()

        self.opName = "Extract"

    def _infer_target_from_question(self):
        for alias in sorted(self.FIELD_ALIASES, key=len, reverse=True):
            if alias in self.question:
                return self.FIELD_ALIASES[alias]
        return ["Quantity", "Revenue", "Extended Selling"]

    def _extract_numeric_value(self, item, label):
        pattern = re.compile(
            rf"(?im)^{re.escape(label)}:\s*(-?\d[\d,]*(?:\.\d+)?)%?\.$"
        )
        match = pattern.search(item)
        if not match:
            pattern = re.compile(
                rf"(?im)^{re.escape(label)}:\s*(-?\d[\d,]*(?:\.\d+)?)%?$"
            )
            match = pattern.search(item)
        if not match:
            return None
        return float(match.group(1).replace(",", ""))

    def execute(self, LLMclient, chatModel, ctxManager):
        extracted_values = []

        for item in self.data_list:
            for label in self.extract_target:
                value = self._extract_numeric_value(item, label)
                if value is not None:
                    extracted_values.append(value)
                    break

        return extracted_values, ctxManager



