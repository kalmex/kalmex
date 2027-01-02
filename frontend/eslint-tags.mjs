// A lint rule: a name used only as a tag (<Window>, <motion.div>) counts as used, so every other unused name can be an error.
export const tags = {
  rules: { used: { create: ({ sourceCode }) => ({
    JSXOpeningElement(node) {
      let name = node.name
      while (name.type === 'JSXMemberExpression') name = name.object
      if (name.type === 'JSXIdentifier') sourceCode.markVariableAsUsed(name.name, node)
    },
  }) } },
}
