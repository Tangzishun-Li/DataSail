/** 文件预览与试运行共用同一坐标系，列索引从 0 开始，行号包含表头。 */
export function columnLetter(index: number): string {
  if (!Number.isSafeInteger(index) || index < 0) return ''
  let letter = ''
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    letter = String.fromCharCode(65 + ((n - 1) % 26)) + letter
  }
  return letter
}

export function cellAddress(cell: { index: number; row: number }): string {
  const col = columnLetter(cell.index)
  return col && Number.isSafeInteger(cell.row) && cell.row > 0 ? col + cell.row : ''
}
