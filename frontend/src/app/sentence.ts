/** "sensor_output" as a person writes it: "Sensor output". */
export function sentence(code: string): string {
  const text = code.replace(/[._]/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
