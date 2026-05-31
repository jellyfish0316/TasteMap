import UIKit
import UniformTypeIdentifiers

final class ShareViewController: UIViewController {
  private let statusLabel: UILabel = {
    let label = UILabel()
    label.translatesAutoresizingMaskIntoConstraints = false
    label.font = .preferredFont(forTextStyle: .headline)
    label.textAlignment = .center
    label.text = "Opening TasteMap..."
    label.numberOfLines = 0
    return label
  }()

  override func viewDidLoad() {
    super.viewDidLoad()
    view.backgroundColor = .systemBackground
    view.addSubview(statusLabel)
    NSLayoutConstraint.activate([
      statusLabel.centerXAnchor.constraint(equalTo: view.centerXAnchor),
      statusLabel.centerYAnchor.constraint(equalTo: view.centerYAnchor),
      statusLabel.leadingAnchor.constraint(greaterThanOrEqualTo: view.leadingAnchor, constant: 24),
      statusLabel.trailingAnchor.constraint(lessThanOrEqualTo: view.trailingAnchor, constant: -24),
    ])

    findSharedURL { [weak self] sourceURL in
      DispatchQueue.main.async {
        guard let self else { return }
        guard let sourceURL else {
          self.statusLabel.text = "No supported URL found."
          self.completeAfterDelay()
          return
        }
        self.openTasteMap(with: sourceURL)
      }
    }
  }

  private func findSharedURL(completion: @escaping (URL?) -> Void) {
    guard let items = extensionContext?.inputItems as? [NSExtensionItem] else {
      completion(nil)
      return
    }

    let providers = items.flatMap { $0.attachments ?? [] }
    loadURL(from: providers, typeIdentifier: UTType.url.identifier) { url in
      if let url {
        completion(url)
        return
      }
      self.loadURL(from: providers, typeIdentifier: UTType.plainText.identifier, completion: completion)
    }
  }

  private func loadURL(
    from providers: [NSItemProvider],
    typeIdentifier: String,
    completion: @escaping (URL?) -> Void
  ) {
    guard let provider = providers.first(where: { $0.hasItemConformingToTypeIdentifier(typeIdentifier) }) else {
      completion(nil)
      return
    }

    provider.loadItem(forTypeIdentifier: typeIdentifier, options: nil) { item, _ in
      if let url = item as? URL {
        completion(url)
        return
      }
      if let text = item as? String {
        completion(Self.firstWebURL(in: text))
        return
      }
      if let data = item as? Data, let text = String(data: data, encoding: .utf8) {
        completion(Self.firstWebURL(in: text))
        return
      }
      completion(nil)
    }
  }

  private func openTasteMap(with sourceURL: URL) {
    var components = URLComponents()
    components.scheme = "tastemap"
    components.host = "import"
    components.queryItems = [URLQueryItem(name: "url", value: sourceURL.absoluteString)]

    guard let appURL = components.url else {
      completeAfterDelay()
      return
    }

    extensionContext?.open(appURL) { [weak self] _ in
      self?.extensionContext?.completeRequest(returningItems: nil)
    }
  }

  private func completeAfterDelay() {
    DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in
      self?.extensionContext?.completeRequest(returningItems: nil)
    }
  }

  private static func firstWebURL(in text: String) -> URL? {
    let pattern = #"https?://[^\s<>"']+"#
    guard let range = text.range(of: pattern, options: .regularExpression) else { return nil }
    let trailingPunctuation = CharacterSet(charactersIn: ".,)]}>\"'")
    return URL(string: String(text[range]).trimmingCharacters(in: trailingPunctuation))
  }
}
