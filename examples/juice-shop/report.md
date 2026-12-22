# API map of http://localhost:3000

20 scripts, 99 endpoints, 1 potential secret(s), 90 strings filtered as noise.

## Warnings

- Scripts on other hosts were skipped (add with --scope): js.maxmind.com
- Other hosts, left out of the Burp export (add with --scope): api.ipinfodb.com, arb1.arbitrum.io, binaries.soliditylang.org, eth-goerli.gateway.pokt.network and 4 more, see the report

## Potential secrets

| Severity | Kind | Value | Note | Source |
|---|---|---|---|---|
| low | Hard-coded credential | `testingPassword = IamUse…ing (17 chars)` | matched by name only | `http://localhost:3000/main.js:6482:4848` |

## Endpoints

`GET?` marks a guessed method. `{name}` in front of a path is an unresolved base URL.

| Method | URL | Parameters | Score | Tags | Source |
|---|---|---|---|---|---|
| GET | `{baseUrl}/api` | `query: module, apikey` | 100 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:118565` |
| GET | `/api/Addresss` |  | 100 |  | `http://localhost:3000/main.js:3186:7344` |
| POST | `/api/Addresss/` | `body: country, fullName, mobileNum, zipCode, streetAddress, city, state` | 100 |  | `http://localhost:3000/main.js:3186:7513` |
| DELETE | `/api/Addresss/{addresssId}` |  | 100 |  | `http://localhost:3000/main.js:3186:7688` |
| GET | `/api/Addresss/{addresssId}` |  | 100 |  | `http://localhost:3000/main.js:3186:7425` |
| PUT | `/api/Addresss/{addresssId}` | `body: country, fullName, mobileNum, zipCode, streetAddress, city, state` | 100 |  | `http://localhost:3000/main.js:3186:7599` |
| POST | `/api/BasketItems/` | `body: ProductId, BasketId, quantity` | 100 |  | `http://localhost:3000/main.js:3518:1179` |
| DELETE | `/api/BasketItems/{basketItemId}` |  | 100 |  | `http://localhost:3000/main.js:3518:1088` |
| GET | `/api/BasketItems/{basketItemId}` |  | 100 |  | `http://localhost:3000/main.js:3518:910` |
| PUT | `/api/BasketItems/{basketItemId}` | `body: quantity` | 100 |  | `http://localhost:3000/main.js:3518:999` |
| GET | `/api/Cards` |  | 100 |  | `http://localhost:3000/main.js:6550:903` |
| POST | `/api/Cards/` | `body: fullName, cardNum, expMonth, expYear` | 100 |  | `http://localhost:3000/main.js:6550:1072` |
| DELETE | `/api/Cards/{cardId}` |  | 100 |  | `http://localhost:3000/main.js:6550:1156` |
| GET | `/api/Cards/{cardId}` |  | 100 |  | `http://localhost:3000/main.js:6550:984` |
| GET | `/api/Challenges/` | `query: key, name, sort` | 100 |  | `http://localhost:3000/main.js:1:14197` |
| POST | `/api/Complaints/` | `body: UserId, message` | 100 |  | `http://localhost:3000/main.js:6502:152` |
| GET | `/api/Deliverys` |  | 100 |  | `http://localhost:3000/main.js:6550:524` |
| GET | `/api/Deliverys/{deliveryId}` |  | 100 |  | `http://localhost:3000/main.js:6550:605` |
| GET | `/api/Feedbacks/` |  | 100 |  | `http://localhost:3000/main.js:1:12455` |
| POST | `/api/Feedbacks/` | `body: UserId, captchaId, captcha, comment, rating` | 100 |  | `http://localhost:3000/main.js:1:12548` |
| DELETE | `/api/Feedbacks/{feedbackId}` |  | 100 |  | `http://localhost:3000/main.js:1:12632` |
| GET | `/api/Hints/` |  | 100 |  | `http://localhost:3000/main.js:6598:146` |
| PUT | `/api/Hints/{hintId}` | `body: unlocked` | 100 |  | `http://localhost:3000/main.js:6598:229` |
| GET | `/api/Products/` |  | 100 |  | `http://localhost:3000/main.js:6437:267` |
| GET | `/api/Products/{productId}` | `query: d` | 100 |  | `http://localhost:3000/main.js:6437:359` |
| PUT | `/api/Products/{productId}` | `body: price` | 100 |  | `http://localhost:3000/main.js:6437:499` |
| GET | `/api/Quantitys/` |  | 100 |  | `http://localhost:3000/main.js:6437:1647` |
| PUT | `/api/Quantitys/{quantityId}` | `body: quantity` | 100 |  | `http://localhost:3000/main.js:6437:1730` |
| GET | `/api/Recycles/` |  | 100 |  | `http://localhost:3000/main.js:3190:144` |
| POST | `/api/Recycles/` | `body: UserId, AddressId, quantity, isPickUp, date` | 100 |  | `http://localhost:3000/main.js:3190:237` |
| POST | `/api/SecurityAnswers/` | `body: UserId, answer, SecurityQuestionId` | 100 |  | `http://localhost:3000/main.js:6453:155` |
| GET | `/api/SecurityQuestions/` |  | 100 |  | `http://localhost:3000/main.js:6453:464` |
| POST | `/api/Users/` | `body: email, password, passwordRepeat, securityQuestion, securityAnswer` | 100 | users | `http://localhost:3000/main.js:2767:18925` |
| GET | `/api/Users/{dialogDataId}` |  | 100 | users | `http://localhost:3000/main.js:2767:18837` |
| GET | `/assets/i18n/{i18nId}.json` | `query: enforceLoading` | 100 |  | `http://localhost:3000/main.js:6429:1950` |
| GET? | `/file-upload` |  | 50 | upload | `http://localhost:3000/main.js:6502:1145` |
| GET | `/redirect` | `query: to` | 70 | url-parameter | `http://localhost:3000/main.js:6554:10027` |
| POST | `/rest/2fa/disable` | `body: password` | 100 |  | `http://localhost:3000/main.js:6506:512` |
| POST | `/rest/2fa/setup` | `body: password, setupToken, initialToken` | 100 |  | `http://localhost:3000/main.js:6506:368` |
| GET | `/rest/2fa/status` |  | 100 |  | `http://localhost:3000/main.js:6506:265` |
| POST | `/rest/2fa/verify` | `body: tmpToken, totpToken` | 100 |  | `http://localhost:3000/main.js:6506:88` |
| GET | `/rest/admin/application-configuration` |  | 100 | admin | `http://localhost:3000/main.js:3295:1523` |
| GET | `/rest/admin/application-version` |  | 100 | admin | `http://localhost:3000/main.js:3518:162` |
| GET | `/rest/basket/{basketId}` |  | 100 |  | `http://localhost:3000/main.js:3518:805` |
| POST | `/rest/basket/{basketId}/checkout` | `body: couponData, orderDetails` | 100 |  | `http://localhost:3000/main.js:3518:1272` |
| PUT | `/rest/basket/{basketId}/coupon/{couponControl}` |  | 100 |  | `http://localhost:3000/main.js:3518:1440` |
| GET | `/rest/captcha/` |  | 100 |  | `http://localhost:3000/main.js:6449:155` |
| POST | `/rest/chat` | `body: messages` | 100 |  | `http://localhost:3000/main.js:6655:942` |
| GET | `/rest/continue-code` |  | 100 |  | `http://localhost:3000/main.js:510:6971` |
| GET | `/rest/continue-code-findIt` |  | 100 |  | `http://localhost:3000/main.js:510:7098` |
| PUT | `/rest/continue-code-findIt/apply/{applyId}` |  | 100 |  | `http://localhost:3000/main.js:510:7497` |
| GET | `/rest/continue-code-fixIt` |  | 100 |  | `http://localhost:3000/main.js:510:7231` |
| PUT | `/rest/continue-code-fixIt/apply/{applyId}` |  | 100 |  | `http://localhost:3000/main.js:510:7638` |
| PUT | `/rest/continue-code/apply/{applyId}` |  | 100 |  | `http://localhost:3000/main.js:510:7362` |
| GET | `/rest/country-mapping` |  | 100 |  | `http://localhost:3000/main.js:3506:123` |
| GET | `/rest/deluxe-membership` |  | 100 |  | `http://localhost:3000/main.js:2767:19896` |
| POST | `/rest/deluxe-membership` | `body: paymentMode, paymentId` | 100 |  | `http://localhost:3000/main.js:2767:20019` |
| GET | `/rest/image-captcha/` |  | 100 |  | `http://localhost:3000/main.js:6522:116` |
| GET | `/rest/languages` |  | 100 |  | `http://localhost:3000/main.js:3518:451` |
| POST | `/rest/memories` | `body: image, caption` | 100 | file-upload | `http://localhost:3000/main.js:6586:668` |
| GET | `/rest/memories/` |  | 100 |  | `http://localhost:3000/main.js:6586:747` |
| GET | `/rest/order-history` |  | 100 |  | `http://localhost:3000/main.js:6562:152` |
| GET | `/rest/order-history/orders` |  | 100 |  | `http://localhost:3000/main.js:6562:231` |
| PUT | `/rest/order-history/{orderHistoryId}/delivery-status` | `body: deliveryStatus` | 100 |  | `http://localhost:3000/main.js:6562:337` |
| GET | `/rest/passkey/credentials` |  | 100 | credentials | `http://localhost:3000/main.js:6482:3306` |
| DELETE | `/rest/passkey/credentials/{credentialId}` |  | 100 | credentials | `http://localhost:3000/main.js:6482:3396` |
| POST | `/rest/passkey/login-options` | `body: email` | 100 |  | `http://localhost:3000/main.js:6482:2904` |
| POST | `/rest/passkey/login-verify` | `body: assertion, authToken` | 100 |  | `http://localhost:3000/main.js:6482:2989` |
| GET | `/rest/passkey/register-options` |  | 100 |  | `http://localhost:3000/main.js:6482:3115` |
| POST | `/rest/passkey/register-verify` | `body: attestation, regToken` | 100 |  | `http://localhost:3000/main.js:6482:3189` |
| PATCH | `/rest/products/reviews` | `body: id, message` | 100 |  | `http://localhost:3000/main.js:6465:349` |
| POST | `/rest/products/reviews` | `body: id` | 100 |  | `http://localhost:3000/main.js:6465:442` |
| GET | `/rest/products/search` | `query: q` | 100 |  | `http://localhost:3000/main.js:6437:150` |
| GET | `/rest/products/{productDataId}/reviews` |  | 100 |  | `http://localhost:3000/main.js:6465:150` |
| PUT | `/rest/products/{productDataId}/reviews` | `body: message, author` | 100 |  | `http://localhost:3000/main.js:6465:250` |
| GET | `/rest/repeat-notification` | `query: challenge` | 100 |  | `http://localhost:3000/main.js:510:6824` |
| GET | `/rest/saveLoginIp` |  | 100 |  | `http://localhost:3000/main.js:2767:19790` |
| GET | `/rest/tags` |  | 100 |  | `http://localhost:3000/main.js:6617:118` |
| GET | `/rest/track-order/{queryParamsId}` |  | 100 |  | `http://localhost:3000/main.js:6445:176` |
| GET | `/rest/user/authentication-details/` |  | 100 | user | `http://localhost:3000/main.js:2767:18706` |
| GET | `/rest/user/change-password` | `query: current, new, repeat` | 100 | user | `http://localhost:3000/main.js:2767:19219` |
| POST | `/rest/user/data-export` | `body: answer, format` | 100 | user | `http://localhost:3000/main.js:6522:512` |
| POST | `/rest/user/erasure-request` |  | 100 | user | `http://localhost:3000/main.js:6522:421` |
| POST | `/rest/user/login` | `body: email, password, oauth` | 100 | user | `http://localhost:3000/main.js:2767:19036` |
| POST | `/rest/user/reset-password` | `body: email, answer, new, repeat` | 100 | user | `http://localhost:3000/main.js:2767:19400` |
| GET | `/rest/user/security-question` | `query: email` | 100 | user | `http://localhost:3000/main.js:6453:559` |
| GET | `/rest/user/whoami` | `query: fields` | 100 | user | `http://localhost:3000/main.js:2767:19565` |
| GET | `/rest/wallet/balance` |  | 100 |  | `http://localhost:3000/main.js:6550:153` |
| PUT | `/rest/wallet/balance` | `body: balance, paymentId` | 100 |  | `http://localhost:3000/main.js:6550:230` |
| GET | `/rest/web3/nftMintListen` |  | 100 |  | `http://localhost:3000/main.js:1:14098` |
| GET | `/rest/web3/nftUnlocked` |  | 100 |  | `http://localhost:3000/main.js:1:14002` |
| POST | `/rest/web3/submitKey` | `body: privateKey` | 100 |  | `http://localhost:3000/main.js:1:14367` |
| POST | `/rest/web3/walletExploitAddress` | `body: walletAddress` | 100 |  | `http://localhost:3000/main.js:1:14642` |
| POST | `/rest/web3/walletNFTVerify` | `body: walletAddress` | 100 |  | `http://localhost:3000/main.js:1:14501` |
| POST | `/snippets/fixes` | `body: key, selectedFix` | 80 |  | `http://localhost:3000/coding-challenge-page.component-BOWkjkOR.js:3:4802` |
| GET | `/snippets/fixes/{challengeKey}` |  | 70 |  | `http://localhost:3000/coding-challenge-page.component-BOWkjkOR.js:3:4720` |
| POST | `/snippets/verdict` | `body: key, selectedLines` | 80 |  | `http://localhost:3000/coding-challenge-page.component-BOWkjkOR.js:3:5110` |
| GET | `/snippets/{challengeKey}` |  | 60 |  | `http://localhost:3000/coding-challenge-page.component-BOWkjkOR.js:3:4431` |
| GET? | `/socket.io` |  | 50 | websocket | `http://localhost:3000/main.js:3506:38066` |

## Requests to other hosts

| Method | URL | Parameters | Score | Tags | Source |
|---|---|---|---|---|---|
| GET? | `https://accounts.google.com/o/oauth2/v2/auth` |  | 60 |  | `http://localhost:3000/main.js:6482:4250` |
| GET? | `https://api.ipinfodb.com/v3/ip-country/` | `query: key, format, callback` | 70 | url-parameter | `http://localhost:3000/scripts.js:1:15237` |
| GET? | `https://arb1.arbitrum.io/rpc` |  | 50 |  | `http://localhost:3000/chunk-efcD3uPo.js:4:93064` |
| GET | `https://binaries.soliditylang.org/bin/list.json` |  | 80 |  | `http://localhost:3000/web3-sandbox.module-DhjOzxRO.js:1:5535` |
| GET | `https://eth-goerli.gateway.pokt.network/v1/lb/{applicationId}` |  | 100 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:130802` |
| GET? | `https://ethereum-sepolia.blockpi.network/v1/rpc/public` |  | 60 |  | `http://localhost:3000/faucet.module-CoXa6ab1.js:1:3979` |
| GET? | `https://ethereum.api.nodesmith.io/v1/goerli/jsonrpc` |  | 60 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:129508` |
| GET? | `https://ethereum.api.nodesmith.io/v1/kovan/jsonrpc` |  | 60 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:129582` |
| GET? | `https://ethereum.api.nodesmith.io/v1/mainnet/jsonrpc` |  | 60 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:129278` |
| GET? | `https://ethereum.api.nodesmith.io/v1/rinkeby/jsonrpc` |  | 60 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:129432` |
| GET? | `https://ethereum.api.nodesmith.io/v1/ropsten/jsonrpc` |  | 60 |  | `http://localhost:3000/chunk-efcD3uPo.js:2:129355` |
| GET? | `https://goerli-rollup.arbitrum.io/rpc` |  | 50 |  | `http://localhost:3000/chunk-efcD3uPo.js:4:93160` |
| GET? | `https://rinkeby.arbitrum.io/rpc` |  | 50 |  | `http://localhost:3000/chunk-efcD3uPo.js:4:93111` |
| GET | `https://www.googleapis.com/oauth2/v1/userinfo` | `query: alt, access_token` | 100 |  | `http://localhost:3000/main.js:2767:19677` |

## Client-side routes

- `/2fa/enter`
- `/403`
- `/about`
- `/accounting`
- `/address/create`
- `/address/edit/:addressId`
- `/address/saved`
- `/address/select`
- `/administration`
- `/basket`
- `/bee-haven`
- `/change-password`
- `/chatbot`
- `/chatbot/conversation`
- `/coding-challenge`
- `/coding-challenge/:challengeKey`
- `/complain`
- `/contact`
- `/conversation/:id`
- `/data-export`
- `/delivery-method`
- `/deluxe-membership`
- `/forgot-password`
- `/hacking-instructor`
- `/juicy-nft`
- `/last-login-ip`
- `/login`
- `/order-completion`
- `/order-completion/:id`
- `/order-history`
- `/order-summary`
- `/passkeys`
- `/payment`
- `/payment/:entity`
- `/photo-wall`
- `/privacy-policy`
- `/privacy-security`
- `/recycle`
- `/register`
- `/saved-payment-methods`
- `/score-board`
- `/search`
- `/track-result`
- `/track-result/new`
- `/two-factor-authentication`
- `/wallet`
- `/wallet-web3`
- `/web3-sandbox`
