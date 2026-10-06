def calculate(expr: str) -> int:
    def helper(idx: int) -> tuple[int, int]:
        stack: list[int] = []
        num = 0
        op = "+"
        while idx < len(expr):
            ch = expr[idx]
            if ch.isdigit():
                num = num * 10 + int(ch)
            if ch == "(":
                num, idx = helper(idx + 1)
            if (not ch.isdigit() and ch not in {" ", "("}) or idx == len(expr) - 1:
                if op == "+":
                    stack.append(num)
                elif op == "-":
                    stack.append(-num)
                elif op == "*":
                    stack.append(stack.pop() * num)
                elif op == "/":
                    stack.append(int(stack.pop() / num))
                op = ch
                num = 0
                if ch == ")":
                    return sum(stack), idx
            idx += 1
        return sum(stack), idx

    result, _ = helper(0)
    return result
