// Отчёт Allure одним HTML-файлом: собирается на своей машине из артефакта allure-results.
export default {
  name: "Автотесты",
  output: "allure-report",
  plugins: { awesome: { options: { singleFile: true, reportLanguage: "ru" } } },
};
